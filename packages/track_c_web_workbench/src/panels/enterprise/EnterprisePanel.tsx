import { EnterpriseSwitcher } from "./EnterpriseSwitcher";
import { NotesBoard } from "./NotesBoard";

export function EnterprisePanel() {
  return (
    <div className="space-y-4">
      <EnterpriseSwitcher />
      <NotesBoard />
    </div>
  );
}
