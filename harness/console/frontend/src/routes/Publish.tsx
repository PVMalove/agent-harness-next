/* `#/publish`, the former Publication page: since design v4 R8 it is the «Публикация и Release Gate»
   tab of «Отчёты и публикация» (navigation.ts highlights the Reports menu item for this route). */
import { Reports } from "./Reports";

export { defaultBatch } from "../reports/preflight";

export function Publish() {
  return <Reports initialTab="publish" />;
}
