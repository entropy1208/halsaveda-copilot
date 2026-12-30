'use client';

import { useState, useRef, useEffect } from 'react';

interface Source {
  title: string;
  url: string;
  score: number;
}

interface Message {
  role: 'user' | 'assistant';
  content: string;
  sources?: Source[];
  timestamp?: string;
}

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
  const [totalQueries, setTotalQueries] = useState<number | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  useEffect(() => {
    const fetchStats = async () => {
      try {
        const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
        const response = await fetch(`${apiUrl}/api/stats/usage`);
        const data = await response.json();
        setTotalQueries(data.total_queries);
      } catch (e) {
        // Stats unavailable — header simply omits the counter
      }
    };
    fetchStats();
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || loading) return;
    await sendMessage(input.trim());
  };

  const handleExampleClick = async (question: string) => {
    if (loading) return;
    await sendMessage(question);
  };

  const sendMessage = async (userMessage: string) => {
    setInput('');

    const timestamp = new Date().toLocaleTimeString('en-US', {
      hour: '2-digit',
      minute: '2-digit',
    });

    setMessages((prev) => [...prev, { role: 'user', content: userMessage, timestamp }]);
    setLoading(true);

    try {
      const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
      const controller = new AbortController();
      const timeoutId = setTimeout(() => controller.abort(), 30000);

      const response = await fetch(`${apiUrl}/api/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: userMessage }),
        signal: controller.signal,
      });

      clearTimeout(timeoutId);
      if (!response.ok) throw new Error('API error');

      const data = await response.json();

      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: data.answer,
          sources: data.sources,
          timestamp: new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }),
        },
      ]);

      if (totalQueries !== null) setTotalQueries(totalQueries + 1);
    } catch (error) {
      const errorMsg =
        error instanceof Error && error.name === 'AbortError'
          ? 'That took too long to answer. Try a shorter or simpler question.'
          : "Couldn't reach HälsaVeda just now. Please try again in a moment.";

      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: errorMsg,
          timestamp: new Date().toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit' }),
        },
      ]);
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
          {totalQueries !== null && (
            <span className="text-xs text-[#5C6F6C] tabular-nums">
              {totalQueries.toLocaleString('en-US')} questions answered
            </span>
          )}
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
                    onClick={() => handleExampleClick(q)}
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
            <MessageBubble key={i} message={msg} />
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
        <form onSubmit={handleSubmit} className="max-w-4xl mx-auto">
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

// Answers use **bold** and "- " lists. Lists read fine as text; bold does not.
function withBold(text: string) {
  return text
    .split(/\*\*(.+?)\*\*/g)
    .map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

function MessageBubble({ message }: { message: Message }) {
  const isUser = message.role === 'user';

  return (
    <div className={`flex mb-6 ${isUser ? 'justify-end' : 'justify-start'}`}>
      <div className="max-w-2xl w-full sm:w-auto">
        <div
          className={`rounded-2xl px-5 py-4 ${
            isUser
              ? 'bg-[#1D4E4A] text-white'
              : 'bg-white border border-[#1D4E4A]/10 text-[#1A2B28]'
          }`}
        >
          <div className="text-sm leading-relaxed whitespace-pre-wrap">{withBold(message.content)}</div>
        </div>

        <div className={`text-[11px] text-[#5C6F6C]/70 mt-1.5 px-1 ${isUser ? 'text-right' : ''}`}>
          {message.timestamp}
        </div>

        {message.sources && message.sources.length > 0 && (
          <div className="mt-4">
            <div className="text-[11px] font-semibold uppercase tracking-[0.1em] text-[#5C6F6C] px-1 mb-2">
              Sources
            </div>
            <SourceList sources={message.sources} />
          </div>
        )}
      </div>
    </div>
  );
}

function SourceList({ sources }: { sources: Source[] }) {
  return (
    <div className="space-y-2">
      {sources.map((src, idx) => (
        <SourceItem key={idx} source={src} index={idx} />
      ))}
    </div>
  );
}

function SourceItem({ source, index }: { source: Source; index: number }) {
  let domain = '1177.se';
  try {
    domain = new URL(source.url).hostname.replace('www.', '');
  } catch {
    // keep default
  }

  const relevancePct = Math.round(source.score * 100);

  return (
    <a
      href={source.url}
      target="_blank"
      rel="noopener noreferrer"
      className="group flex items-start gap-3 rounded-lg bg-white border border-[#1D4E4A]/10
                 border-l-[3px] border-l-[#B8923F] pl-3.5 pr-3 py-2.5
                 hover:border-[#1D4E4A]/25 hover:bg-[#1D4E4A]/[0.02] transition-colors
                 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#1D4E4A]/40"
    >
      <span
        className="flex-shrink-0 mt-0.5 flex h-5 w-5 items-center justify-center rounded-full
                   bg-[#1D4E4A]/8 text-[10px] font-semibold text-[#1D4E4A] tabular-nums"
      >
        {index + 1}
      </span>
      <span className="flex-1 min-w-0">
        <span className="block text-xs font-medium text-[#1A2B28] group-hover:text-[#1D4E4A] transition-colors truncate">
          {source.title}
        </span>
        <span className="block text-[11px] text-[#5C6F6C] mt-0.5">
          {domain} · {relevancePct}% match
        </span>
      </span>
    </a>
  );
}
