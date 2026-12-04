/* The confirmation of a trash icon of the sessions panel (#1355): what `batch mark-delete` marks
   (the task's closed batches, a batch, or one dispatch, each batch with its dispatches), the
   live batches a task skips, and the operator's name and reason the coordinator records. The
   confirm button stays disabled until both are filled. Ids are plain React text. */
import { useEffect, useId, useRef, useState } from "react";
import { useI18n } from "../i18n";
import { shortDispatch } from "../dispatchId";
import type { DeleteTarget } from "./ActivityViews";

const HEADINGS: Record<DeleteTarget["selector"], string> = {
  ticket: "Пометить задачу на удаление",
  batch: "Пометить batch на удаление",
  dispatch: "Пометить dispatch на удаление",
};

export function MarkDeleteConfirm({
  target,
  onConfirm,
  onClose,
}: {
  target: DeleteTarget;
  onConfirm: (approvedBy: string, reason: string) => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const [approver, setApprover] = useState("");
  const [reason, setReason] = useState("");

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog || dialog.open) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }, []);

  const ready = approver.trim() !== "" && reason.trim() !== "";
  return (
    <dialog
      ref={ref}
      className="board-dialog board-confirm"
      id="mark-delete-confirm"
      aria-labelledby={titleId}
      data-selector={target.selector}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <div className="board-modal-head">
        <div>
          <span className="eyebrow">{t("Корзина")}</span>
          <h2 id={titleId}>
            {t(HEADINGS[target.selector])}: {target.selector === "dispatch" ? shortDispatch(target.value) : target.value}
          </h2>
        </div>
        <button className="icon-btn" type="button" aria-label={t("Закрыть")} onClick={onClose}>
          ✕
        </button>
      </div>
      {target.selector === "ticket" ? (
        <p className="small">{t("Будут помечены все закрытые batch задачи.")}</p>
      ) : null}
      <ul className="mark-delete-list" data-mark-delete-list>
        {target.batches.map((batch) => (
          <li key={batch.batch_id} data-batch={batch.batch_id}>
            <b>batch {batch.batch_id}</b>
            <ul>
              {batch.dispatches.map((dispatch) => (
                <li key={dispatch} data-dispatch={dispatch}>
                  {dispatch}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
      {target.skipped.length > 0 ? (
        <p className="small muted" data-mark-delete-skipped>
          {t("Живые batch не помечаются: {batches}", { batches: target.skipped.join(", ") })}
        </p>
      ) : null}
      <label className="field">
        <span>{t("Кто подтверждает")}</span>
        <input id="mark-delete-approver" value={approver} onChange={(event) => setApprover(event.target.value)} />
      </label>
      <label className="field">
        <span>{t("Причина")}</span>
        <input id="mark-delete-reason" value={reason} onChange={(event) => setReason(event.target.value)} />
      </label>
      <p className="board-confirm-note">
        {t("Сервер запустит batch mark-delete как мутирующий job; координатор проверит состояние batch сам.")}
      </p>
      <div className="actions">
        <button className="btn" type="button" onClick={onClose}>
          {t("Отмена")}
        </button>
        <button
          className="btn primary"
          type="button"
          id="mark-delete-ok"
          disabled={!ready}
          onClick={() => onConfirm(approver, reason)}
        >
          {t("Пометить на удаление")}
        </button>
      </div>
    </dialog>
  );
}
