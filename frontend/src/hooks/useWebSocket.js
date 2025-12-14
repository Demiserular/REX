import { useEffect, useState, useRef } from 'react';

export const useWebSocket = (url = 'ws://localhost:8000/ws') => {
  const wsRef = useRef(null);
  const [isConnected, setIsConnected] = useState(false);
  const [events, setEvents] = useState([]);

  useEffect(() => {
    const ws = new WebSocket(url);
    wsRef.current = ws;

    ws.addEventListener('open', () => {
      console.log('WebSocket connected');
      setIsConnected(true);
    });

    ws.addEventListener('close', () => {
      setIsConnected(false);
    });

    ws.addEventListener('message', (evt) => {
      try {
        const payload = JSON.parse(evt.data);
        if (payload && payload.type) {
          setEvents(prev => [...prev, payload]);
        }
      } catch (err) {
        // Non-json message - ignore
      }
    });

    return () => {
      try {
        ws.close();
      } catch (e) {}
    };
  }, [url]);

  return { socket: wsRef.current, isConnected, events };
};