import { useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { useTheme } from 'next-themes';
import SyntaxHighlighter from 'react-syntax-highlighter';
import { atomOneDark, atomOneLight } from 'react-syntax-highlighter/dist/esm/styles/hljs';
import { CardDescription, CardHeader, CardTitle } from '@/components/ui/card';

/** Consistent card header: icon tile, title, description and an optional right-side slot. */
export function SectionHeader({ icon, title, description, badge, action }: {
  icon: React.ReactNode; title: string; description?: React.ReactNode; badge?: React.ReactNode; action?: React.ReactNode;
}) {
  return (
    <CardHeader className="border-b pb-4">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border bg-background text-foreground shadow-xs">
          {icon}
        </div>
        <div className="min-w-0 flex-1">
          <CardTitle className="flex items-center gap-2 text-base">
            {title}
            {badge}
          </CardTitle>
          {description && <CardDescription className="mt-1">{description}</CardDescription>}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
    </CardHeader>
  );
}

// ── Copy-to-clipboard helper ──────────────────────────────────────────────────
export function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    });
  };
  return (
    <button
      onClick={handleCopy}
      className="ml-2 p-1 rounded hover:bg-muted transition-colors text-muted-foreground hover:text-foreground"
      title="Copy"
    >
      {copied ? <Check className="h-3.5 w-3.5 text-success" /> : <Copy className="h-3.5 w-3.5" />}
    </button>
  );
}

export function CodeBlock({ code, language = '' }: { code: string; language?: string }) {
  const { resolvedTheme } = useTheme();
  const isDark = resolvedTheme === 'dark';

  // Map our language keys to hljs language identifiers
  const langMap: Record<string, string> = {
    bash: 'bash', shell: 'bash', yaml: 'yaml', yml: 'yaml',
    json: 'json', groovy: 'groovy', javascript: 'javascript',
  };
  const hlLang = langMap[language.toLowerCase()] || 'plaintext';

  return (
    <div className="relative rounded-lg border border-border/60 overflow-hidden">
      <div className="flex items-center justify-between px-3 py-1.5 border-b border-border/40"
        style={{ backgroundColor: isDark ? '#282c34' : '#f5f5f5' }}>
        {language && (
          <span className="text-[10px] font-mono uppercase tracking-wider"
            style={{ color: isDark ? '#abb2bf' : '#666' }}>
            {language}
          </span>
        )}
        <CopyButton text={code} />
      </div>
      <SyntaxHighlighter
        language={hlLang}
        style={isDark ? atomOneDark : atomOneLight}
        customStyle={{
          margin: 0,
          padding: '1rem',
          fontSize: '0.75rem',
          lineHeight: '1.6',
          borderRadius: 0,
          background: isDark ? '#282c34' : '#fafafa',
        }}
        wrapLongLines={false}
        showLineNumbers={false}
      >
        {code}
      </SyntaxHighlighter>
    </div>
  );
}
