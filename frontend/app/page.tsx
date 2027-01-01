'use client';

import { useState, useRef, useEffect } from 'react';
import ChatMessage, { Message } from '@/components/ChatMessage';

const API_URL = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
const TIMEOUT_MS = 30_000;

const EXAMPLE_QUESTIONS = [
  'What should I do if I have a severe allergic reaction to insect bites?',
  'How can I manage a migraine attack?',
  'Where can I find support for managing panic disorder in Sweden?',
  'How do I get enough iron on a vegetarian diet in Sweden?',
];

export default function Home() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const addMessage = (message: Omit<Message, 'timestamp'>) => {
    const timestamp = new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' });
    setMessages((prev) => [...prev, { ...message, timestamp }]);
  };

  const ask = async (question: string) => {
    if (!question || loading) return;
    setInput('');
    setLoading(true);
    addMessage({ role: 'user', content: question });

    try {
      const response = await fetch(`${API_URL}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question }),
        signal: AbortSignal.timeout(TIMEOUT_MS),
      });
      if (!response.ok) throw new Error(`API returned ${response.status}`);
      const { answer, sources } = await response.json();
      addMessage({ role: 'assistant', content: answer, sources });
    } catch (error) {
      const timedOut = error instanceof Error && error.name === 'TimeoutError';
      addMessage({
        role: 'assistant',
        content: timedOut
          ? 'That took too long to answer. Try a shorter or simpler question.'
          : "Couldn't reach HälsaVeda just now. Please try again in a moment.",
      });
    }

    setLoading(false);
  };

  return (
    <div className="flex flex-col h-screen bg-[#F7F1E4] font-[family-name:var(--font-public-sans)]">
      {/* HEADER */}
      <header className="border-b border-[#1D4E4A]/10 bg-[#F7F1E4]/95 backdrop-blur-sm sticky top-0 z-10">
        <div className="max-w-4xl mx-auto px-4 sm:px-6 py-4 flex items-center justify-between">
          <button
            onClick={() => {
              setMessages([]);
              setInput('');
            }}
            className="flex items-baseline gap-2 rounded-md focus:outline-none
                       focus-visible:ring-2 focus-visible:ring-[#1D4E4A]/40 focus-visible:ring-offset-2
                       focus-visible:ring-offset-[#F7F1E4] transition-opacity hover:opacity-80"
            aria-label="HälsaVeda — start a new conversation"
          >
            <span className="text-xl font-extrabold tracking-tight text-[#1A2B28]">
              HälsaVeda
            </span>
            <span className="hidden sm:inline text-[10px] font-semibold uppercase tracking-[0.12em] text-[#B8923F]">
              grounded in 1177.se
            </span>
          </button>
        </div>
      </header>

      {/* CHAT AREA */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-8">
        <div className="max-w-4xl mx-auto">
          {/* EMPTY STATE */}
          {messages.length === 0 && (
            <div className="py-8 sm:py-16">
              <div className="text-center space-y-4 mb-12">
                <h1 className="text-4xl sm:text-5xl font-extrabold tracking-tight text-[#1A2B28]">
                  Ask anything about
                  <br />
                  Swedish Healthcare.
                </h1>
                <p className="text-base sm:text-lg text-[#5C6F6C] max-w-xl mx-auto leading-relaxed">
                  Answers grounded in 1177.se, Sweden&rsquo;s official health
                  information service — with sources cited every time.
                </p>
              </div>

              <div className="max-w-lg mx-auto space-y-2">
                <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#5C6F6C] px-1 mb-3">
                  Try asking
                </p>
                {EXAMPLE_QUESTIONS.map((q) => (
                  <button
                    key={q}
                    onClick={() => ask(q)}
                    disabled={loading}
                    className="w-full text-left px-5 py-3.5 rounded-xl bg-white border border-[#1D4E4A]/10
                               text-sm text-[#1A2B28] hover:border-[#1D4E4A]/30 hover:bg-[#1D4E4A]/[0.03]
                               transition-colors disabled:opacity-50 disabled:cursor-not-allowed
                               focus:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4E4A]/40"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* MESSAGES */}
          {messages.map((msg, i) => (
            <ChatMessage key={i} message={msg} />
          ))}

          {/* LOADING */}
          {loading && (
            <div className="flex justify-start mb-6" role="status" aria-live="polite">
              <div className="bg-white border border-[#1D4E4A]/10 rounded-2xl px-5 py-3.5 flex items-center gap-2.5">
                <span className="relative flex h-2 w-2">
                  <span className="absolute inline-flex h-full w-full rounded-full bg-[#1D4E4A]/40 animate-ping motion-reduce:animate-none" />
                  <span className="relative inline-flex h-2 w-2 rounded-full bg-[#1D4E4A]" />
                </span>
                <span className="text-sm text-[#5C6F6C]">Searching 1177.se…</span>
              </div>
            </div>
          )}

          <div ref={messagesEndRef} />
        </div>
      </div>

      {/* INPUT */}
      <div className="border-t border-[#1D4E4A]/10 bg-[#F7F1E4] px-4 sm:px-6 py-5">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            ask(input.trim());
          }}
          className="max-w-4xl mx-auto">
          <div className="flex gap-3">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Write a question…"
              className="flex-1 rounded-xl border border-[#1D4E4A]/15 bg-white px-5 py-3.5 text-sm text-[#1A2B28]
                         placeholder:text-[#5C6F6C]/60 focus:outline-none focus-visible:ring-2
                         focus-visible:ring-[#1D4E4A]/40 focus:border-[#1D4E4A]/40 transition-colors"
              disabled={loading}
              autoFocus
            />
            <button
              type="submit"
              disabled={loading || !input.trim()}
              className="bg-[#1D4E4A] hover:bg-[#163B38] disabled:bg-[#1D4E4A]/25 disabled:cursor-not-allowed
                         text-white px-6 py-3.5 rounded-xl font-semibold text-sm transition-colors
                         focus:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4E4A]/40 focus-visible:ring-offset-2"
            >
              Send
            </button>
          </div>
          <p className="text-[11px] text-[#5C6F6C]/70 mt-2.5 px-1">
            Not a substitute for professional medical advice. For emergencies, call 112.{' '}
            <a
              href="https://www.1177.se/hitta-vard/"
              target="_blank"
              rel="noopener noreferrer"
              className="underline decoration-[#5C6F6C]/30 hover:decoration-[#1D4E4A] hover:text-[#1D4E4A] transition-colors"
            >
              Find a vårdcentral near you ↗
            </a>
          </p>
        </form>
      </div>
    </div>
  );
}
