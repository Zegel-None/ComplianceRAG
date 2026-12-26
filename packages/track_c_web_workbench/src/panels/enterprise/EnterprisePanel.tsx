import { EnterpriseSwitcher } from "./EnterpriseSwitcher";
import { NotesBoard } from "./NotesBoard";

export function EnterprisePanel() {
  return (
    <div className="space-y-3">
      <EnterpriseSwitcher />
      <NotesBoard />
    </div>
  );
}
