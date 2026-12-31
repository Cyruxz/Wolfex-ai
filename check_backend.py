"""Checks the AI model Wolfex is set to use, with one short question. Doesn't load voice or desktop tools."""
import ai_model
from config import LOCAL_LLM_BASE_URL, LOCAL_LLM_MODEL, GEMINI_MODEL

QUESTION = 'Reply with: Wolfex connection ready'


def ask(provider):
    if provider == 'claude':
        return ai_model.claude_once(QUESTION)
    if provider == 'gemini':
        return ai_model.gemini_client().models.generate_content(model=GEMINI_MODEL, contents=QUESTION).text
    from openai import OpenAI
    client = OpenAI(base_url=LOCAL_LLM_BASE_URL, api_key='local', timeout=90.0, max_retries=0)
    response = client.chat.completions.create(
        model=LOCAL_LLM_MODEL, messages=[{'role': 'user', 'content': QUESTION}], max_tokens=30)
    return response.choices[0].message.content


def main():
    print(f'Checking {ai_model.label()}')
    try:
        content = (ask(ai_model.provider()) or '').strip()
        if not content:
            raise ValueError('Model returned no text')
        print(content)
        return 0
    except ai_model.ActionError as error:
        print(f'Connection check failed: {error}')
    except Exception as exc:
        print(f'Connection check failed ({type(exc).__name__}). Verify the server, endpoint, key and model.')
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
