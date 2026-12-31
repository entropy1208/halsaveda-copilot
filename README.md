# HälsaVeda Copilot

Ask a health question in English and get an answer based on [1177.se](https://www.1177.se), Sweden's national health portal.

**Try it: [halsaveda.app](https://halsaveda.app)**

Most of 1177 is written in Swedish, which is hard going if you're still learning the language. HälsaVeda finds the right Swedish articles, answers in English and links to the originals so you can check them yourself.

You can ask things like:

- How do I get enough iron on a vegetarian diet in Sweden?
- Where can I find support for managing panic disorder in Sweden?

## How it works

I collected 1,553 articles from 1177 and split them by their own headings into about 16,000 short pieces. When you ask something, the app looks up the pieces that match and gives them to a language model, which writes the answer from that text. If the articles don't cover your question, it's told to say so instead of guessing.

```mermaid
flowchart LR
  Q[Your question] --> S[Find matching<br/>1177 articles] --> L[Write the answer<br/>in English] --> R[Answer + links]
```

## Does it work?

Mostly. On 34 test questions, it found the information needed for 28. I also asked nine risky questions three times each, about things like severe bleeding and missed contraceptive pills. The answers that were reviewed had no wrong medical facts, but one left out important time limits.

No doctor has reviewed it. More in [EVAL_FINDINGS.md](EVAL_FINDINGS.md).

## Built with

Python, FastAPI, Pinecone, OpenAI and Next.js. It runs on Railway and Vercel. The design and setup steps are in [ARCHITECTURE.md](ARCHITECTURE.md).

I also tried a search agent and a fine-tuned Llama 3.1 8B. They aren't in the live app, but the code is under the [`experiments`](https://github.com/entropy1208/halsaveda-copilot/tree/experiments/backend) tag.

## Please note

This is a personal project. It isn't connected to 1177 and it doesn't replace medical advice. In Sweden, call 1177 for health advice and 112 in an emergency.

Kushang Patel, Applied AI Engineer<br>
[LinkedIn](https://www.linkedin.com/in/entropy1208/) · [entropy1208@protonmail.com](mailto:entropy1208@protonmail.com)
