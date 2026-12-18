## 🚀 Ollama API Documentation: Gemma 4:E4B
**Base URL:** `http://YOUR_OLLAMA_HOST:11434`

### 1. Simple Generation (REST API)
Use this endpoint for single-turn tasks like summarization or code completion.

```bash
curl http://YOUR_OLLAMA_HOST:11434/api/generate -d '{
  "model": "gemma4:e4b",
  "prompt": "Write a Python function to calculate Fibonacci numbers.",
  "stream": false
}'
```

### 2. Chat Completions (Conversational)
Use this for multi-turn dialogues. This model supports a **128K context window**, making it great for long conversations.

```bash
curl http://YOUR_OLLAMA_HOST:11434/api/chat -d '{
  "model": "gemma4:e4b",
  "messages": [
    { "role": "system", "content": "You are a helpful coding assistant." },
    { "role": "user", "content": "How do I reverse a list in Python?" }
  ],
  "stream": false
}'
```

---

### 🐍 Python Integration
First, install the library: `pip install ollama`

```python
import ollama

client = ollama.Client(host='http://YOUR_OLLAMA_HOST:11434')

response = client.chat(model='gemma4:e4b', messages=[
  {
    'role': 'user',
    'content': 'Explain the difference between a list and a tuple.',
  },
])

print(response['message']['content'])
```

---

### 🌐 JavaScript / Node.js Integration
First, install the library: `npm install ollama`

```javascript
import { Ollama } from 'ollama'

const ollama = new Ollama({ host: 'http://YOUR_OLLAMA_HOST:11434' })

const response = await ollama.chat({
  model: 'gemma4:e4b',
  messages: [{ role: 'user', content: 'Why is Gemma 4:E4B good for edge devices?' }],
})

console.log(response.message.content)
```

---

### 🖼️ Multimodal (Vision) Support
Since Gemma 4:E4B is multimodal, you can pass base64 encoded images to the `/api/generate` or `/api/chat` endpoints.

**Example Request Body:**
```json
{
  "model": "gemma4:e4b",
  "prompt": "What is in this image?",
  "images": ["iVBORw0KGgoAAAANSUhEUgAA..."]
}
```

---

### 💡 Developer Tips
* **Streaming:** For a better UI experience, set `"stream": true` and handle the response chunks as they arrive.
* **Thinking Mode:** If your version of Gemma 4 supports it, you can toggle the "Thinking" capability by adding `"options": {"num_predict": -1}` to the request to allow for deeper reasoning.
* **Port Forwarding:** Ensure port `11434` is open on the host firewall at `YOUR_OLLAMA_HOST` to allow external connections.