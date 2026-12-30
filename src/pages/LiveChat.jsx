import { useCallback, useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { chatApi } from '../services/api';
import { getFriendlyErrorMessage } from '../services/errors';
import './LiveChat.css';

const QUICK_PROMPTS = [
  'How do I grow paddy?',
  'What causes yellowing in cotton leaves?',
  'How do I check a plant?',
];

const WELCOME_MESSAGE = name => ({
  id: 'welcome',
  from: 'assistant',
  text: `Hello${name ? `, ${name}` : ''}. I am your AgriDiag agricultural assistant. Ask me about crops, soil health, plant diseases, irrigation, or how to use AgriDiag.`,
  time: new Date(),
});

function formatTime(date) {
  return date.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' });
}

export default function LiveChat() {
  const { user } = useAuth();
  const firstName = user?.name?.trim().split(/\s+/)[0] || '';
  const [messages, setMessages] = useState([WELCOME_MESSAGE(firstName)]);
  const [input, setInput] = useState('');
  const [typing, setTyping] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(true);
  const [error, setError] = useState('');
  const inputRef = useRef(null);
  const bottomRef = useRef(null);

  const loadHistory = useCallback(async () => {
    setLoadingHistory(true);
    try {
      const response = await chatApi.history();
      const saved = (response.data?.messages || []).map(item => ({
        id: item.id,
        from: item.role === 'assistant' ? 'assistant' : 'user',
        text: item.content,
        time: new Date(item.created_at),
      }));
      setMessages(saved.length > 0 ? saved : [WELCOME_MESSAGE(firstName)]);
    } catch {
      setMessages([WELCOME_MESSAGE(firstName)]);
    } finally {
      setLoadingHistory(false);
    }
  }, [firstName]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages, typing]);

  const sendMessage = async message => {
    const text = message.trim();
    if (!text || typing) return;

    const tempId = `temp-user-${Date.now()}`;
    setError('');
    setMessages(current => [
      ...current,
      { id: tempId, from: 'user', text, time: new Date() },
    ]);
    setInput('');
    setTyping(true);

    try {
      const response = await chatApi.send(text);
      const { user_message: userMsg, assistant_message: assistantMsg } = response.data;
      setMessages(current => [
        ...current.filter(m => m.id !== tempId),
        {
          id: userMsg.id,
          from: 'user',
          text: userMsg.content,
          time: new Date(userMsg.created_at),
        },
        {
          id: assistantMsg.id,
          from: 'assistant',
          text: assistantMsg.content,
          time: new Date(assistantMsg.created_at),
        },
      ]);
    } catch (requestError) {
      setMessages(current => current.filter(m => m.id !== tempId));
      setInput(text);
      setError(getFriendlyErrorMessage(requestError, 'chat'));
    } finally {
      setTyping(false);
      inputRef.current?.focus();
    }
  };

  const handleSubmit = event => {
    event.preventDefault();
    sendMessage(input);
  };

  const startOver = async () => {
    if (typing) return;
    setError('');
    try {
      await chatApi.clear();
    } catch {
      // Fall back to resetting local view if clear fails.
    }
    setMessages([WELCOME_MESSAGE(firstName)]);
    setInput('');
    inputRef.current?.focus();
  };

  return (
    <main className="support-page">
      <div className="support-container">
        <header className="support-heading">
          <div>
            <span className="support-kicker">GROWER SUPPORT</span>
            <h1>Let’s figure it out.</h1>
            <p>AI-powered agricultural guidance tailored to your AgriDiag role.</p>
          </div>
          <div className="support-service-note">
            <span className="support-availability-dot" />
            <span>AI Agricultural Assistant · Available now</span>
          </div>
        </header>

        <div className="support-layout">
          <section className="conversation-panel" aria-label="AgriDiag assistant conversation">
            <header className="conversation-header">
              <div className="conversation-agent-mark" aria-hidden="true">A</div>
              <div className="conversation-agent">
                <strong>AgriDiag AI assistant</strong>
                <span>Agricultural guidance &amp; platform support</span>
              </div>
              <button
                type="button"
                className="conversation-reset"
                onClick={startOver}
                disabled={typing || loadingHistory}
              >
                Clear chat
              </button>
            </header>

            <div className="conversation-messages" aria-live="polite">
              <div className="conversation-date-divider"><span>Today</span></div>
              {messages.map(message => (
                <article
                  key={message.id}
                  className={`conversation-message ${message.from === 'user' ? 'from-user' : 'from-assistant'}`}
                >
                  {message.from === 'assistant' && (
                    <span className="conversation-message-mark" aria-hidden="true">A</span>
                  )}
                  <div className="conversation-message-body">
                    {message.from === 'assistant' && (
                      <span className="conversation-sender">AgriDiag assistant</span>
                    )}
                    {message.from === 'assistant' ? (
                      <div className="conversation-markdown">
                        <ReactMarkdown>{message.text}</ReactMarkdown>
                      </div>
                    ) : (
                      <p>{message.text}</p>
                    )}
                    <time dateTime={message.time.toISOString()}>{formatTime(message.time)}</time>
                  </div>
                </article>
              ))}
              {typing && (
                <div className="conversation-message from-assistant" role="status" aria-label="Assistant is replying">
                  <span className="conversation-message-mark" aria-hidden="true">A</span>
                  <div className="conversation-typing" aria-hidden="true">
                    <span /><span /><span />
                  </div>
                </div>
              )}
              <div ref={bottomRef} />
            </div>

            {error && (
              <div className="conversation-error" role="alert">
                {error}
              </div>
            )}

            <div className="conversation-prompts">
              <span className="conversation-prompts-label">NOT SURE WHERE TO START?</span>
              <div className="conversation-prompt-list">
                {QUICK_PROMPTS.map(prompt => (
                  <button
                    type="button"
                    key={prompt}
                    className="conversation-prompt"
                    disabled={typing}
                    onClick={() => sendMessage(prompt)}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>

            <form className="conversation-composer" onSubmit={handleSubmit}>
              <label className="support-visually-hidden" htmlFor="chat-input">Message the AgriDiag assistant</label>
              <textarea
                ref={inputRef}
                id="chat-input"
                rows="1"
                maxLength={1000}
                placeholder="Ask an agricultural or AgriDiag question…"
                value={input}
                onChange={event => setInput(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter' && !event.shiftKey) {
                    event.preventDefault();
                    sendMessage(input);
                  }
                }}
              />
              <button
                type="submit"
                className="conversation-send"
                disabled={!input.trim() || typing}
                aria-label="Send message"
              >
                <span>Send</span><span aria-hidden="true">↗</span>
              </button>
              <span className="conversation-composer-hint">Enter to send · Shift + Enter for a new line</span>
            </form>
          </section>

          <aside className="support-sidebar">
            <section className="support-sidebar-card support-sidebar-intro">
              <span className="support-kicker">HERE TO HELP</span>
              <h2>A useful next step starts with a good question.</h2>
              <p>
                Ask about crop cultivation, soil health, plant diseases, irrigation, or how to
                use AgriDiag tools.
              </p>
            </section>

            <section className="support-sidebar-card">
              <span className="support-kicker">EXPLORE AGRIDIAG</span>
              <Link className="support-resource-link" to="/diagnose">
                <span><strong>Check a plant</strong><small>Upload a leaf photo</small></span>
                <span aria-hidden="true">↗</span>
              </Link>
              <Link className="support-resource-link" to="/plants">
                <span><strong>Browse the plant library</strong><small>Symptoms and care guidance</small></span>
                <span aria-hidden="true">↗</span>
              </Link>
              <Link className="support-resource-link" to="/history">
                <span><strong>Review your history</strong><small>Return to saved results</small></span>
                <span aria-hidden="true">↗</span>
              </Link>
            </section>

            <p className="support-disclaimer">
              AI-assisted agricultural information is not a confirmed diagnosis or a substitute for
              professional agronomy advice. Consult a qualified agricultural expert for critical
              crop or chemical decisions.
            </p>
          </aside>
        </div>
      </div>
    </main>
  );
}
