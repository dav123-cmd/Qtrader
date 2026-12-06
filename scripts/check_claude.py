import os
from dotenv import load_dotenv
import anthropic

load_dotenv()

api_key = os.getenv("ANTHROPIC_API_KEY")
if not api_key:
    print(" Error: ANTHROPIC_API_KEY not found in .env file.")
    exit(1)

client = anthropic.Anthropic(api_key=api_key)

try:
    message = client.messages.create(
        model="claude-3-5-sonnet-latest",
        max_tokens=100,
        messages=[
            {"role": "user", "content": "Reply with only the word: WORKING"}
        ]
    )
    print("Success! Claude responded:", message.content[0].text)
except anthropic.AuthenticationError:
    print(" Authentication Error: Check that your API key is valid and copied completely.")
except anthropic.BadRequestError as e:
    print(f" Bad Request (often billing/credit related): {e.message}")
except Exception as e:
    print(f" Unexpected Error: {e}")
