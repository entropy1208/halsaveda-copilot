interface Source {
  title: string;
  url: string;
  score: number;
}

export interface Message {
  role: 'user' | 'assistant';
  content: string;
  sources?: Source[];
  timestamp?: string;
}

// Answers use **bold** and "- " lists. Lists read fine as text; bold does not.
function withBold(text: string) {
  return text
    .split(/\*\*(.+?)\*\*/g)
    .map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

export default function ChatMessage({ message }: { message: Message }) {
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
