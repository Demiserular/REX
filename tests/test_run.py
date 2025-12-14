import requests


def main() -> None:
	r = requests.post(
		"http://127.0.0.1:8000/api/run",
		json={"query": "What is the capital of France?", "models": ["openai/gpt-4"]},
	)
	print(r.status_code)
	print(r.json())


if __name__ == "__main__":
	main()
