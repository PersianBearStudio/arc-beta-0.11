import { useEffect, useState } from "react";
import { Icon } from "./ui";
import { actions, useStore } from "../lib/store";
import { makeT } from "../lib/i18n";

/**
 * The `question` tool pauses the agent until the user answers. This card renders
 * one or more questions with optional choices, plus a free-form answer field.
 */
export function QuestionCard() {
  const state = useStore();
  const t = makeT(state.lang);
  const request = state.questions[0];
  const [answers, setAnswers] = useState<Record<number, string>>({});

  useEffect(() => {
    setAnswers({});
  }, [request?.id]);

  if (!request) return null;
  const questions = request.questions || [];
  const single = questions.length === 1;
  const submit = (override?: Record<number, string>) => {
    const values = override ?? answers;
    const list = questions.map((_, index) => (values[index] || "").trim() || t("question.skipped"));
    void actions.answerQuestion(request.id, list);
  };
  const choose = (index: number, label: string) => {
    const question = questions[index];
    if (question.multiple) {
      const current = (answers[index] || "")
        .split(",")
        .map((part) => part.trim())
        .filter(Boolean);
      const next = current.includes(label) ? current.filter((part) => part !== label) : [...current, label];
      setAnswers((prev) => ({ ...prev, [index]: next.join(", ") }));
      return;
    }
    const next = { ...answers, [index]: label };
    setAnswers(next);
    if (single) submit(next);
  };
  const picked = (index: number, label: string) =>
    (answers[index] || "")
      .split(",")
      .map((part) => part.trim())
      .includes(label);

  return (
    <div className="shell-consent question-shell">
      <div className="question-card">
        <div className="question-head">
          <span className="consent-icon" aria-hidden="true">
            <Icon name="chat" size={18} />
          </span>
          <div className="question-title">
            <strong>{t("question.title")}</strong>
            {!single && <span>{t("question.many")}</span>}
          </div>
        </div>
        {questions.map((question, index) => (
          <div key={index} className="question-item">
            {question.header && <span className="question-tag">{question.header}</span>}
            <p className="question-text">{question.question}</p>
            {question.options && question.options.length > 0 && (
              <div className="question-options">
                {question.options.map((option) => (
                  <button
                    key={option.label}
                    type="button"
                    className={`question-option${picked(index, option.label) ? " picked" : ""}`}
                    title={option.description || ""}
                    onClick={() => choose(index, option.label)}
                  >
                    <span className="question-option-label">{option.label}</span>
                    {option.description && <span className="question-option-desc">{option.description}</span>}
                  </button>
                ))}
              </div>
            )}
            <input
              className="question-input"
              value={answers[index] || ""}
              placeholder={question.options?.length ? t("question.orType") : t("question.placeholder")}
              onChange={(event) => setAnswers((prev) => ({ ...prev, [index]: event.target.value }))}
              onKeyDown={(event) => {
                if (event.key === "Enter" && (single || question.options?.length === 0)) submit();
              }}
            />
          </div>
        ))}
        <div className="question-actions">
          <button type="button" className="solid-btn" onClick={() => submit()}>
            {t("question.send")}
          </button>
        </div>
      </div>
    </div>
  );
}
