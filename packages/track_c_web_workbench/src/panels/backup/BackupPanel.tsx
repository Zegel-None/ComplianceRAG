import { BackupRestore } from "./BackupRestore";
import { BackupWizard } from "./BackupWizard";

export function BackupPanel() {
  return (
    <div className="space-y-3">
      <BackupWizard />
      <BackupRestore />
    </div>
  );
}
