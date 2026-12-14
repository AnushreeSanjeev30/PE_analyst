// Questions for management, drafted from the deal's evidence (discrepancies, adjustments, flags)
// and edited by the analyst. Drafting again only adds questions for new evidence.
import { useCallback, useEffect, useState } from "react";
import { extractErrorMessage } from "../../lib/api";
import {
  QUESTION_PRIORITIES,
  QUESTION_STATUSES,
  QUESTION_TOPICS,
  createQuestion,
  generateQuestions,
  listQuestions,
  updateQuestion,
} from "../../lib/diligence";
import type { Question, QuestionStatus } from "../../lib/diligence";
import { Empty, SeverityPill, SourceLink, Tone } from "./shared";

const STATUS_LABEL: Record<QuestionStatus, string> = {
  draft: "Draft",
  ready: "Ready",
  sent: "Sent",
  answered: "Answered",
  closed: "Closed",
  dismissed: "Dismissed",
};

const capital = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

function QuestionCard({ question, save }: { question: Question; save: (fields: Parameters<typeof updateQuestion>[1]) => Promise<string | null> }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(question.text);
  const [answering, setAnswering] = useState(false);
  const [answer, setAnswer] = useState(question.answer ?? "");
  const [error, setError] = useState<string | null>(null);

  async function apply(fields: Parameters<typeof updateQuestion>[1], done?: () => void) {
    const failure = await save(fields);
    setError(failure);
    if (!failure) done?.();
  }

  return (
    <li className={`px-4 py-3 ${question.status === "dismissed" ? "opacity-60" : ""}`}>
      <div className="flex flex-wrap items-center gap-2">
        <SeverityPill severity={question.priority} />
        <span className="eyebrow">{question.topic}</span>
        {question.edited && <Tone tone="info">Edited</Tone>}
        {question.stale && <Tone tone="warning">Evidence changed</Tone>}
        <span className="flex-1" />
        <select
          aria-label="Status"
          value={question.status}
          onChange={(e) => apply({ status: e.target.value as QuestionStatus })}
          className="h-7 rounded border px-1.5 text-xs"
        >
          {QUESTION_STATUSES.map((status) => (
            <option key={status} value={status} disabled={status === "answered" && !question.answer}>
              {STATUS_LABEL[status]}
            </option>
          ))}
        </select>
        <select
          aria-label="Priority"
          value={question.priority}
          onChange={(e) => apply({ priority: e.target.value as Question["priority"] })}
          className="h-7 rounded border px-1.5 text-xs"
        >
          {QUESTION_PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {capital(p)}
            </option>
          ))}
        </select>
      </div>

      {editing ? (
        <div className="mt-2">
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} className="block w-full rounded border px-2 py-1.5 text-sm" />
          <div className="mt-2 flex gap-2">
            <button type="button" disabled={!text.trim()} onClick={() => apply({ text }, () => setEditing(false))} className="btn btn-primary px-3 py-1 text-xs">
              Save
            </button>
            <button type="button" onClick={() => { setText(question.text); setEditing(false); }} className="btn btn-ghost px-3 py-1 text-xs">
              Cancel
            </button>
          </div>
        </div>
      ) : (
        <p className="mt-2 text-sm text-[var(--text-primary)]">{question.text}</p>
      )}

      {question.evidence.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1">
          {question.evidence.slice(0, 3).map((item, i) => (
            <SourceLink key={i} documentId={item.document_id} documentName={item.document_name} locator={item.locator} />
          ))}
        </div>
      )}

      {question.answer && !answering && (
        <div className="mt-2 rounded border-l-2 border-[var(--status-good)] bg-[var(--surface-2)] px-3 py-2 text-sm text-[var(--text-secondary)]">
          <span className="eyebrow mr-2">Answer</span>
          {question.answer}
        </div>
      )}
      {answering && (
        <div className="mt-2">
          <textarea
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            rows={3}
            placeholder="Management's answer, as received"
            className="block w-full rounded border px-2 py-1.5 text-sm"
          />
          <div className="mt-2 flex gap-2">
            <button type="button" disabled={!answer.trim()} onClick={() => apply({ answer }, () => setAnswering(false))} className="btn btn-primary px-3 py-1 text-xs">
              Save answer
            </button>
            <button type="button" onClick={() => setAnswering(false)} className="btn btn-ghost px-3 py-1 text-xs">
              Cancel
            </button>
          </div>
        </div>
      )}

      {!editing && !answering && (
        <div className="mt-2 flex gap-1">
          <button type="button" onClick={() => setEditing(true)} className="btn btn-ghost px-2 py-0.5 text-xs">
            Edit
          </button>
          <button type="button" onClick={() => setAnswering(true)} className="btn btn-ghost px-2 py-0.5 text-xs">
            {question.answer ? "Edit answer" : "Record answer"}
          </button>
        </div>
      )}
      {error && <p className="mt-1 text-xs text-[var(--status-critical-fg)]">{error}</p>}
    </li>
  );
}

export function QuestionsPanel({ dealId, onChange }: { dealId: string; onChange?: () => void }) {
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showClosed, setShowClosed] = useState(false);
  const [draft, setDraft] = useState({ text: "", topic: "other", priority: "medium" });

  const load = useCallback(async () => {
    try {
      setQuestions(await listQuestions(dealId));
      setError(null);
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }, [dealId]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load on mount / deal change
    load();
  }, [load]);

  async function generate() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await generateQuestions(dealId);
      setQuestions(result.questions);
      setNotice(result.created ? `Drafted ${result.created} new question${result.created === 1 ? "" : "s"}.` : "No new evidence to ask about.");
      onChange?.();
    } catch (err) {
      setError(extractErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function add() {
    try {
      await createQuestion(dealId, draft);
      setDraft({ ...draft, text: "" });
      await load();
      onChange?.();
    } catch (err) {
      setError(extractErrorMessage(err));
    }
  }

  if (!questions) return <p className="text-sm text-[var(--text-muted)]">{error ?? "Loading..."}</p>;

  const closed = new Set<QuestionStatus>(["answered", "closed", "dismissed"]);
  const shown = questions.filter((q) => showClosed || !closed.has(q.status));
  const byTopic = QUESTION_TOPICS.map((topic) => [topic, shown.filter((q) => q.topic === topic)] as const).filter(
    ([, items]) => items.length > 0,
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" disabled={busy} onClick={generate} className="btn btn-primary">
          {busy ? "Drafting..." : "Draft questions from evidence"}
        </button>
        <label className="flex items-center gap-2 text-sm text-[var(--text-secondary)]">
          <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
          Show answered and dismissed ({questions.filter((q) => closed.has(q.status)).length})
        </label>
        <span className="flex-1" />
        {notice && <span className="text-sm text-[var(--text-secondary)]">{notice}</span>}
      </div>
      {error && <p className="text-sm text-[var(--status-critical-fg)]">{error}</p>}

      {shown.length === 0 ? (
        <Empty>
          {questions.length === 0
            ? "No questions yet. Draft them from the deal's discrepancies, adjustments and red flags, or write your own below."
            : "Every question is answered or dismissed."}
        </Empty>
      ) : (
        byTopic.map(([topic, items]) => (
          <section key={topic} className="panel">
            <h3 className="eyebrow border-b border-[var(--border-hairline)] px-4 py-2">
              {capital(topic)} <span className="mono ml-1">{items.length}</span>
            </h3>
            <ul className="divide-y divide-[var(--gridline)]">
              {items.map((question) => (
                <QuestionCard
                  key={question.id}
                  question={question}
                  save={async (fields) => {
                    try {
                      const updated = await updateQuestion(question.id, fields);
                      setQuestions((current) => (current ?? []).map((q) => (q.id === updated.id ? { ...updated, stale: q.stale } : q)));
                      onChange?.();
                      return null;
                    } catch (err) {
                      return extractErrorMessage(err);
                    }
                  }}
                />
              ))}
            </ul>
          </section>
        ))
      )}

      <section className="panel p-4">
        <div className="eyebrow">Your own question</div>
        <div className="mt-2 flex flex-wrap items-end gap-3">
          <textarea
            value={draft.text}
            onChange={(e) => setDraft({ ...draft, text: e.target.value })}
            rows={2}
            placeholder="e.g. Please provide the monthly revenue by customer for FY2024."
            className="block min-w-80 flex-1 rounded border px-2 py-1.5 text-sm"
          />
          <select aria-label="Topic" value={draft.topic} onChange={(e) => setDraft({ ...draft, topic: e.target.value })} className="h-9 rounded border px-2 text-sm">
            {QUESTION_TOPICS.map((t) => (
              <option key={t} value={t}>
                {capital(t)}
              </option>
            ))}
          </select>
          <select aria-label="Priority" value={draft.priority} onChange={(e) => setDraft({ ...draft, priority: e.target.value })} className="h-9 rounded border px-2 text-sm">
            {QUESTION_PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {capital(p)}
              </option>
            ))}
          </select>
          <button type="button" disabled={!draft.text.trim()} onClick={add} className="btn btn-secondary">
            Add question
          </button>
        </div>
      </section>
    </div>
  );
}
