/* Marking a closed batch for deletion from its header in «Сессии» (#1355, v4 R6). The trash icon
   opens this inline confirmation: the batch with its dispatches, the operator's name and reason the
   coordinator records. «Удалить…» hands the catalog command `batch-mark-delete` to the screen's
   command panel, which opens the server-driven confirmation of its class and runs the mutating
   job; the coordinator checks the batch state again, and a refusal is shown as is. */
import { useId, useState } from "react";
import type { RunRequest } from "../commands/CommandPanel";
import { useI18n } from "../i18n";
import { shortDispatch } from "../dispatchId";
import type { LocalJob } from "../ws/jobs";
import type { DeleteTarget } from "./ActivityViews";

export const MARK_DELETE_COMMAND = "batch-mark-delete";

/** The approval time the coordinator records: UTC, to the second. */
export const utcSeconds = (now: Date = new Date()): string => `${now.toISOString().slice(0, 19)}Z`;

/** The run request of a confirmed marking; the command panel asks the server's confirmation. */
export function markDeleteRequest(
  target: DeleteTarget,
  approvedBy: string,
  reason: string,
  t: (text: string, values?: Readonly<Record<string, string | number>>) => string,
): RunRequest {
  return {
    command_id: MARK_DELETE_COMMAND,
    values: { batch: target.batch_id, approved_by: approvedBy.trim(), approved_at: utcSeconds(), reason: reason.trim() },
    reason: t("Пометить batch {batch} на удаление: координатор проверит, что batch закрыт.", { batch: target.batch_id }),
    context: target.dispatches.join("\n"),
    nonce: Date.now(),
  };
}

/** The result line of a finished marking job: ok, or the last line the coordinator printed. */
export function markDeleteNotice(job: LocalJob, batch: string, t: (text: string, values?: Readonly<Record<string, string | number>>) => string) {
  if (job.phase === "completed" && job.returncode === 0) return { kind: "ok" as const, text: t("{target}: помечено на удаление", { target: batch }) };
  const tail = job.output.map((fragment) => fragment.text).join("").trim().split("\n").at(-1) ?? "";
  return {
    kind: "err" as const,
    text: t("{target}: пометка на удаление отклонена — {detail}", { target: batch, detail: tail || job.error || job.phase }),
  };
}

export function BatchDeleteConfirm({
  target,
  onConfirm,
  onClose,
}: {
  target: DeleteTarget;
  onConfirm: (approvedBy: string, reason: string) => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const titleId = useId();
  const [approver, setApprover] = useState("");
  const [reason, setReason] = useState("");
  const ready = approver.trim() !== "" && reason.trim() !== "";
  return (
    <div className="ds-aa-confirm" id="mark-delete-confirm" role="group" aria-labelledby={titleId} data-batch={target.batch_id}>
      <div id={titleId}>
        {t("Удалить batch")} <b>{target.batch_id}</b>?
      </div>
      <div className="ds-aa-confirm-list" data-mark-delete-list title={target.dispatches.join("\n")}>
        {t("{count} dispatch", { count: target.dispatches.length })}:{" "}
        {target.dispatches.map((dispatch, index) => (
          <span key={dispatch} data-dispatch={dispatch}>
            {index ? ", " : ""}
            {shortDispatch(dispatch)}
          </span>
        ))}
      </div>
      <div className="ds-aa-confirm-fields">
        <input
          id="mark-delete-approver"
          className="ds-aa-select"
          placeholder={t("Кто подтверждает")}
          aria-label={t("Кто подтверждает")}
          value={approver}
          onChange={(event) => setApprover(event.target.value)}
        />
        <input
          id="mark-delete-reason"
          className="ds-aa-select"
          placeholder={t("Причина")}
          aria-label={t("Причина")}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
        />
      </div>
      <div className="ds-aa-confirm-btns">
        <button type="button" className="ds-btn ds-btn-sm ds-btn-ghost" onClick={onClose}>
          {t("Отмена")}
        </button>
        <button type="button" className="ds-btn ds-btn-sm ds-btn-primary" id="mark-delete-ok" disabled={!ready} onClick={() => onConfirm(approver, reason)}>
          {t("Удалить…")}
        </button>
      </div>
    </div>
  );
}
