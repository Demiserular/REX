package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/url"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/stdout/stdouttrace"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	"go.opentelemetry.io/otel/sdk/trace"
	semconv "go.opentelemetry.io/otel/semconv/v1.26.0"
)

var (
	httpRequestsTotal = prometheus.NewCounterVec(
		prometheus.CounterOpts{
			Name: "fanout_http_requests_total",
			Help: "Total HTTP requests handled by the fanout-service.",
		},
		[]string{"method", "path", "status"},
	)

	httpRequestLatencyMs = prometheus.NewHistogramVec(
		prometheus.HistogramOpts{
			Name:    "fanout_http_request_latency_ms",
			Help:    "HTTP request latency in milliseconds.",
			Buckets: []float64{5, 10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000},
		},
		[]string{"method", "path"},
	)

	fanoutSize = prometheus.NewHistogram(
		prometheus.HistogramOpts{
			Name:    "fanout_calls_per_request",
			Help:    "Number of calls per fanout request.",
			Buckets: []float64{1, 2, 4, 8, 16, 32, 64},
		},
	)

	geminiCallLatencyMs = prometheus.NewHistogramVec(
		prometheus.HistogramOpts{
			Name:    "fanout_gemini_call_latency_ms",
			Help:    "Per-call latency for Gemini provider calls (milliseconds).",
			Buckets: []float64{50, 100, 250, 500, 1000, 2000, 5000, 10000, 20000, 30000},
		},
		[]string{"model"},
	)

	geminiCallErrorsTotal = prometheus.NewCounterVec(
		prometheus.CounterOpts{
			Name: "fanout_gemini_call_errors_total",
			Help: "Total Gemini provider call errors.",
		},
		[]string{"model", "reason"},
	)
)

type ctxKeyRequestID struct{}

type statusWriter struct {
	http.ResponseWriter
	status int
}

func (w *statusWriter) WriteHeader(status int) {
	w.status = status
	w.ResponseWriter.WriteHeader(status)
}

func logJSON(event string, fields map[string]any) {
	if fields == nil {
		fields = map[string]any{}
	}
	fields["event"] = event
	fields["ts"] = time.Now().UTC().Format(time.RFC3339Nano)

	b, err := json.Marshal(fields)
	if err != nil {
		log.Printf("{\"event\":\"log_marshal_error\",\"error\":%q}", err.Error())
		return
	}
	log.Print(string(b))
}

func getOrCreateRequestID(r *http.Request) string {
	if v := strings.TrimSpace(r.Header.Get("X-Request-Id")); v != "" {
		return v
	}
	b := make([]byte, 12)
	_, _ = rand.Read(b)
	return fmt.Sprintf("%d-%x", time.Now().UnixNano(), b)
}

func requestID(r *http.Request) string {
	if v := r.Context().Value(ctxKeyRequestID{}); v != nil {
		if s, ok := v.(string); ok {
			return s
		}
	}
	return ""
}

type FanoutRequest struct {
	RequestID  string         `json:"request_id"`
	DeadlineMs int            `json:"deadline_ms"`
	Calls      []FanoutCall   `json:"calls"`
	Metadata   map[string]any `json:"metadata,omitempty"`
}

type FanoutCall struct {
	CallID      string  `json:"call_id"`
	Model       string  `json:"model"`
	Prompt      string  `json:"prompt"`
	MaxTokens   int     `json:"max_tokens,omitempty"`
	Temperature float64 `json:"temperature,omitempty"`
}

type FanoutResponse struct {
	RequestID string         `json:"request_id"`
	Results   []FanoutResult `json:"results"`
}

type FanoutResult struct {
	CallID     string  `json:"call_id"`
	Model      string  `json:"model"`
	Text       string  `json:"text"`
	LatencyMs  float64 `json:"latency_ms"`
	TokensUsed int     `json:"tokens_used"`
	CostUSD    float64 `json:"cost_usd"`
	Error      string  `json:"error,omitempty"`
}

type geminiGenerateContentRequest struct {
	Contents          []geminiContent         `json:"contents"`
	GenerationConfig  *geminiGenerationConfig `json:"generationConfig,omitempty"`
	SystemInstruction *geminiContent          `json:"systemInstruction,omitempty"`
}

type geminiGenerationConfig struct {
	MaxOutputTokens *int     `json:"maxOutputTokens,omitempty"`
	Temperature     *float64 `json:"temperature,omitempty"`
}

type geminiContent struct {
	Role  string       `json:"role,omitempty"`
	Parts []geminiPart `json:"parts"`
}

type geminiPart struct {
	Text string `json:"text,omitempty"`
}

type geminiGenerateContentResponse struct {
	Candidates    []geminiCandidate   `json:"candidates"`
	UsageMetadata geminiUsageMetadata `json:"usageMetadata"`
	Error         *geminiAPIError     `json:"error,omitempty"`
}

type geminiCandidate struct {
	Content geminiContent `json:"content"`
}

type geminiUsageMetadata struct {
	PromptTokenCount     int `json:"promptTokenCount"`
	CandidatesTokenCount int `json:"candidatesTokenCount"`
	TotalTokenCount      int `json:"totalTokenCount"`
}

type geminiAPIError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
	Status  string `json:"status"`
}

func main() {
	addr := envOr("FANOUT_ADDR", ":8099")
	shutdownTracing := initTracing("rex-fanout-service")
	defer shutdownTracing()

	prometheus.MustRegister(httpRequestsTotal, httpRequestLatencyMs, fanoutSize, geminiCallLatencyMs, geminiCallErrorsTotal)
	logJSON("service_config", map[string]any{
		"addr":        addr,
		"gemini_base": geminiBaseURL(),
		"gemini_ver":  geminiAPIVersion(),
		"concurrency": fanoutConcurrency(),
		"retries":     fanoutRetries(),
	})

	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", handleHealth)
	mux.HandleFunc("/fanout", handleFanout)
	mux.Handle("/metrics", promhttp.Handler())

	// Wrap with OpenTelemetry HTTP instrumentation (if tracing enabled, spans are exported;
	// otherwise the global provider is a no-op).
	otelHandler := otelhttp.NewHandler(withRequestLogging(withJSON(mux)), "http.server")

	server := &http.Server{
		Addr:              addr,
		Handler:           otelHandler,
		ReadHeaderTimeout: 5 * time.Second,
		ReadTimeout:       30 * time.Second,
		WriteTimeout:      30 * time.Second,
		IdleTimeout:       60 * time.Second,
	}

	logJSON("service_listening", map[string]any{"addr": addr})
	if err := server.ListenAndServe(); err != nil && err != http.ErrServerClosed {
		log.Fatalf("server error: %v", err)
	}
}

func withRequestLogging(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		started := time.Now()
		rid := getOrCreateRequestID(r)
		ctx := context.WithValue(r.Context(), ctxKeyRequestID{}, rid)
		r = r.WithContext(ctx)
		w.Header().Set("X-Request-Id", rid)

		sw := &statusWriter{ResponseWriter: w, status: http.StatusOK}
		next.ServeHTTP(sw, r)

		latencyMs := float64(time.Since(started).Milliseconds())
		httpRequestsTotal.WithLabelValues(r.Method, r.URL.Path, strconv.Itoa(sw.status)).Inc()
		httpRequestLatencyMs.WithLabelValues(r.Method, r.URL.Path).Observe(latencyMs)

		logJSON("http_request", map[string]any{
			"request_id":  rid,
			"method":      r.Method,
			"path":        r.URL.Path,
			"status":      sw.status,
			"latency_ms":  latencyMs,
			"remote_addr": r.RemoteAddr,
		})
	})
}

func handleHealth(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	logJSON("healthz", map[string]any{"request_id": requestID(r)})
	writeJSON(w, http.StatusOK, map[string]any{"ok": true})
}

func handleFanout(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	transportRID := requestID(r)

	apiKey := resolveGeminiKey(r)
	if apiKey == "" {
		writeJSON(w, http.StatusUnauthorized, map[string]any{
			"error": "missing Gemini API key (provide X-Gemini-Key header or set GEMINI_API_KEY env)",
		})
		return
	}

	var req FanoutRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		http.Error(w, fmt.Sprintf("invalid json: %v", err), http.StatusBadRequest)
		return
	}
	if strings.TrimSpace(req.RequestID) == "" {
		req.RequestID = transportRID
	}

	fanoutSize.Observe(float64(len(req.Calls)))

	logJSON("fanout_received", map[string]any{
		"request_id":        transportRID,
		"fanout_request_id": req.RequestID,
		"calls":             len(req.Calls),
		"deadline_ms":       req.DeadlineMs,
	})

	deadline := requestDeadline(req.DeadlineMs)
	ctx, cancel := context.WithTimeout(r.Context(), deadline)
	defer cancel()

	resp := FanoutResponse{RequestID: req.RequestID}
	resp.Results = make([]FanoutResult, len(req.Calls))

	sem := make(chan struct{}, fanoutConcurrency())
	var wg sync.WaitGroup
	client := &http.Client{Timeout: 0, Transport: otelhttp.NewTransport(http.DefaultTransport)}

	for i, call := range req.Calls {
		i := i
		call := call
		wg.Add(1)
		go func() {
			defer wg.Done()
			sem <- struct{}{}
			defer func() { <-sem }()

			result := doGeminiCall(ctx, client, apiKey, call)
			geminiCallLatencyMs.WithLabelValues(call.Model).Observe(result.LatencyMs)
			if result.Error != "" {
				reason := errorReasonFromMessage(result.Error)
				geminiCallErrorsTotal.WithLabelValues(call.Model, reason).Inc()
			}
			resp.Results[i] = result
		}()
	}

	wg.Wait()

	errors := 0
	for _, r := range resp.Results {
		if r.Error != "" {
			errors++
		}
	}
	logJSON("fanout_completed", map[string]any{
		"request_id":        transportRID,
		"fanout_request_id": resp.RequestID,
		"calls":             len(resp.Results),
		"errors":            errors,
	})
	writeJSON(w, http.StatusOK, resp)
}

func withJSON(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		next.ServeHTTP(w, r)
	})
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func envIntOr(key string, fallback int) int {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		i, err := strconv.Atoi(v)
		if err == nil && i > 0 {
			return i
		}
	}
	return fallback
}

func envDurationMsOr(key string, fallback time.Duration) time.Duration {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		ms, err := strconv.Atoi(v)
		if err == nil && ms > 0 {
			return time.Duration(ms) * time.Millisecond
		}
	}
	return fallback
}

func requestDeadline(deadlineMs int) time.Duration {
	if deadlineMs > 0 {
		return time.Duration(deadlineMs) * time.Millisecond
	}
	// Default: keep it conservative so the Python orchestrator can retry upstream.
	return envDurationMsOr("FANOUT_DEFAULT_DEADLINE_MS", 45*time.Second)
}

func resolveGeminiKey(r *http.Request) string {
	if v := strings.TrimSpace(r.Header.Get("X-Gemini-Key")); v != "" {
		return v
	}
	if v := strings.TrimSpace(os.Getenv("GEMINI_API_KEY")); v != "" {
		return v
	}
	return ""
}

func fanoutConcurrency() int {
	return envIntOr("FANOUT_CONCURRENCY", 8)
}

func fanoutRetries() int {
	// Total attempts = retries+1
	return envIntOr("FANOUT_RETRIES", 1)
}

func geminiBaseURL() string {
	return envOr("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com")
}

func geminiAPIVersion() string {
	return envOr("GEMINI_API_VERSION", "v1beta")
}

func normalizeGeminiModel(model string) string {
	m := strings.TrimSpace(model)
	if m == "" {
		return "models/gemini-2.0-flash"
	}
	if strings.HasPrefix(m, "models/") {
		return m
	}
	if strings.Contains(m, "/") {
		parts := strings.Split(m, "/")
		m = parts[len(parts)-1]
	}
	return "models/" + m
}

func doGeminiCall(ctx context.Context, client *http.Client, apiKey string, call FanoutCall) FanoutResult {
	ctx, span := otel.Tracer("fanout-service").Start(ctx, "gemini.generateContent")
	span.SetAttributes(
		attribute.String("provider", "gemini"),
		attribute.String("model", call.Model),
	)
	defer span.End()

	started := time.Now()
	modelPath := normalizeGeminiModel(call.Model)

	genCfg := &geminiGenerationConfig{}
	if call.MaxTokens > 0 {
		v := call.MaxTokens
		genCfg.MaxOutputTokens = &v
	}
	if call.Temperature > 0 {
		v := call.Temperature
		genCfg.Temperature = &v
	}
	if genCfg.MaxOutputTokens == nil && genCfg.Temperature == nil {
		genCfg = nil
	}

	body := geminiGenerateContentRequest{
		Contents: []geminiContent{
			{
				Role:  "user",
				Parts: []geminiPart{{Text: call.Prompt}},
			},
		},
		GenerationConfig: genCfg,
	}

	jsonBody, err := json.Marshal(body)
	if err != nil {
		return FanoutResult{
			CallID: call.CallID,
			Model:  call.Model,
			Error:  fmt.Sprintf("internal_error: marshal request: %v", err),
		}
	}

	u := fmt.Sprintf("%s/%s/%s:generateContent?key=%s", strings.TrimRight(geminiBaseURL(), "/"), geminiAPIVersion(), modelPath, url.QueryEscape(apiKey))

	attempts := fanoutRetries() + 1
	var lastErr error
	var lastStatus int
	for attempt := 1; attempt <= attempts; attempt++ {
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, u, bytes.NewReader(jsonBody))
		if err != nil {
			lastErr = fmt.Errorf("internal_error: new request: %w", err)
			break
		}
		req.Header.Set("Content-Type", "application/json")

		resp, err := client.Do(req)
		if err != nil {
			reason := classifyContextOrNetworkError(err)
			lastErr = fmt.Errorf("%s: %v", reason, err)
			span.SetAttributes(attribute.String("error.reason", reason))
			if attempt < attempts {
				sleepBackoff(ctx, attempt)
				continue
			}
			break
		}
		lastStatus = resp.StatusCode
		b, _ := io.ReadAll(resp.Body)
		_ = resp.Body.Close()

		if resp.StatusCode < 200 || resp.StatusCode >= 300 {
			// Retry on transient failures.
			reason := classifyGeminiHTTPError(resp.StatusCode, string(b))
			lastErr = fmt.Errorf("%s: gemini http %d: %s", reason, resp.StatusCode, strings.TrimSpace(string(b)))
			span.SetAttributes(
				attribute.String("error.reason", reason),
				attribute.Int("http.status_code", resp.StatusCode),
			)
			if attempt < attempts && (resp.StatusCode == 429 || resp.StatusCode >= 500) {
				sleepBackoff(ctx, attempt)
				continue
			}
			break
		}

		var gr geminiGenerateContentResponse
		if err := json.Unmarshal(b, &gr); err != nil {
			lastErr = fmt.Errorf("provider_error: parse response: %v", err)
			span.SetAttributes(attribute.String("error.reason", "provider_error"))
			if attempt < attempts {
				sleepBackoff(ctx, attempt)
				continue
			}
			break
		}

		if gr.Error != nil {
			reason := classifyGeminiHTTPError(gr.Error.Code, gr.Error.Message+" "+gr.Error.Status)
			lastErr = fmt.Errorf("%s: gemini error %d %s: %s", reason, gr.Error.Code, gr.Error.Status, gr.Error.Message)
			span.SetAttributes(
				attribute.String("error.reason", reason),
				attribute.Int("provider.error_code", gr.Error.Code),
				attribute.String("provider.error_status", gr.Error.Status),
			)
			if attempt < attempts && (gr.Error.Code == 429 || gr.Error.Code >= 500) {
				sleepBackoff(ctx, attempt)
				continue
			}
			break
		}

		text := ""
		if len(gr.Candidates) > 0 {
			for _, p := range gr.Candidates[0].Content.Parts {
				if p.Text != "" {
					if text != "" {
						text += "\n"
					}
					text += p.Text
				}
			}
		}

		lat := float64(time.Since(started).Milliseconds())
		return FanoutResult{
			CallID:     call.CallID,
			Model:      call.Model,
			Text:       text,
			LatencyMs:  lat,
			TokensUsed: gr.UsageMetadata.TotalTokenCount,
			CostUSD:    0,
		}
	}

	lat := float64(time.Since(started).Milliseconds())
	if lastErr == nil {
		lastErr = fmt.Errorf("unknown error (status=%d)", lastStatus)
	}
	return FanoutResult{
		CallID:    call.CallID,
		Model:     call.Model,
		LatencyMs: lat,
		Error:     lastErr.Error(),
	}
}

func initTracing(serviceName string) func() {
	if !envBool("OTEL_ENABLED", false) {
		otel.SetTracerProvider(trace.NewTracerProvider())
		otel.SetTextMapPropagator(propagation.TraceContext{})
		return func() {}
	}

	exp, err := stdouttrace.New(stdouttrace.WithPrettyPrint())
	if err != nil {
		logJSON("otel_init_error", map[string]any{"error": err.Error()})
		otel.SetTracerProvider(trace.NewTracerProvider())
		otel.SetTextMapPropagator(propagation.TraceContext{})
		return func() {}
	}

	res, _ := resource.Merge(
		resource.Default(),
		resource.NewWithAttributes(
			semconv.SchemaURL,
			semconv.ServiceName(serviceName),
		),
	)

	tp := trace.NewTracerProvider(
		trace.WithResource(res),
		trace.WithBatcher(exp),
	)
	otel.SetTracerProvider(tp)
	otel.SetTextMapPropagator(propagation.TraceContext{})
	return func() {
		ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
		defer cancel()
		_ = tp.Shutdown(ctx)
	}
}

func envBool(key string, fallback bool) bool {
	v := strings.TrimSpace(os.Getenv(key))
	if v == "" {
		return fallback
	}
	v = strings.ToLower(v)
	return v == "1" || v == "true" || v == "yes" || v == "on"
}

func classifyGeminiHTTPError(status int, body string) string {
	b := strings.ToLower(body)
	if status == http.StatusTooManyRequests {
		if strings.Contains(b, "resource_exhausted") || strings.Contains(b, "quota") {
			return "quota_exhausted"
		}
		return "rate_limited"
	}
	if status == http.StatusUnauthorized || status == http.StatusForbidden {
		return "auth_error"
	}
	if status >= 400 && status < 500 {
		return "invalid_request"
	}
	if status >= 500 {
		return "server_error"
	}
	return "provider_error"
}

func classifyContextOrNetworkError(err error) string {
	if err == nil {
		return "unknown"
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "timeout"
	}
	if errors.Is(err, context.Canceled) {
		return "cancelled"
	}
	// The stdlib's HTTP client often returns context cancellation/timeout as wrapped errors.
	msg := strings.ToLower(err.Error())
	if strings.Contains(msg, "timeout") || strings.Contains(msg, "deadline exceeded") {
		return "timeout"
	}
	return "network_error"
}

func errorReasonFromMessage(msg string) string {
	s := strings.TrimSpace(msg)
	if s == "" {
		return "unknown"
	}
	if i := strings.Index(s, ":"); i > 0 {
		candidate := strings.TrimSpace(s[:i])
		candidate = strings.ReplaceAll(candidate, " ", "_")
		candidate = strings.ToLower(candidate)
		if candidate != "" {
			return candidate
		}
	}
	return "unknown"
}

func sleepBackoff(ctx context.Context, attempt int) {
	// Basic exponential backoff, capped.
	d := time.Duration(200*(1<<max(0, attempt-1))) * time.Millisecond
	if d > 2*time.Second {
		d = 2 * time.Second
	}
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return
	case <-t.C:
		return
	}
}

func max(a, b int) int {
	if a > b {
		return a
	}
	return b
}
