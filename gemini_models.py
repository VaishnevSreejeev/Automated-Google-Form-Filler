import google.generativeai as genai

# Configure your API key
genai.configure(api_key="AIzaSyCOxN0kwCZWG704KBhIr62CtfqyiE1ZJUA")

# Ensure your API key is set. 
# Since you are in a venv, you might have it in an env var or need to paste it here.
# genai.configure(api_key="YOUR_API_KEY") 

print("--- Content Generation Models ---")
for m in genai.list_models():
    # properties are snake_case in the Python object
    if 'generateContent' in m.supported_generation_methods:
        print(f"Name: {m.name}")
        print(f"Display Name: {m.display_name}") 
        print(f"Input Token Limit: {m.input_token_limit}")
        print("-" * 30)
