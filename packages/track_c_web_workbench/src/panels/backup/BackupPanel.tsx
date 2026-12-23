import { BackupRestore } from "./BackupRestore";
import { BackupWizard } from "./BackupWizard";
import { SandboxCleaner } from "./SandboxCleaner";

export function BackupPanel() {
  return (
    <div className="space-y-4">
      <BackupWizard />
      <BackupRestore />
      <SandboxCleaner />
    </div>
  );
}
