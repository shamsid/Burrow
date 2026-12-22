import type { ModelsInfo } from "../lib/api";
import { diskLabel, gigabytes, memoryLabel } from "../lib/format";
import { BurrowMark, Icon } from "./Icons";

interface FirstRunProps {
  models: ModelsInfo | undefined;
  checking: boolean;
  checkFailed: boolean;
  modelReady: boolean;
  fileCount: number;
  onRetryCheck: () => void;
  onOpenModels: () => void;
  onOpenLibrary: () => void;
}

/** Real prerequisites, not a stored tutorial: the guide leaves when Burrow is ready. */
export function FirstRun({
  models,
  checking,
  checkFailed,
  modelReady,
  fileCount,
  onRetryCheck,
  onOpenModels,
  onOpenLibrary,
}: FirstRunProps) {
  const chatModels = (models?.models ?? []).filter((m) => m.role === "chat");
  const active = chatModels.find((m) => m.id === models?.chat_model_id);
  const recommended = chatModels.find((m) => m.id === models?.recommended_chat_model);
  const downloadStarted = chatModels.some((m) => ["queued", "downloading", "verifying", "waiting"].includes(m.status));
  const computerChecked =
    models !== undefined && Number.isFinite(models.memory_mb) && Number.isFinite(models.free_disk_mb);
  const showCheckError = checkFailed || (!checking && !computerChecked);
  const current = !computerChecked ? "computer" : !modelReady ? "model" : "documents";

  return (
    <section className="first-run" aria-labelledby="first-run-title">
      <div className="first-run-intro">
        <span className="first-run-mark">
          <BurrowMark size={32} />
        </span>
        <p id="first-run-title" className="display display-lg">
          Get your first cited answer.
        </p>
        <p>
          Download a model and add your documents. You can do both at the same time. Your documents
          and answers stay on this computer.
        </p>
      </div>

      <ol className="setup-steps">
        <SetupStep
          number={1}
          title="Check this computer"
          done={computerChecked}
          current={current === "computer"}
          detail={
            computerChecked && models
              ? `${memoryLabel(models.memory_mb)} · ${diskLabel(models.free_disk_mb)}`
              : showCheckError
                ? "Burrow couldn’t check this computer."
                : checking
                  ? "Checking memory and disk space…"
                  : "Burrow checks memory and disk space before recommending a model."
          }
          action={
            showCheckError
              ? { label: "Try again", onClick: onRetryCheck, primary: true }
              : undefined
          }
        />
        <SetupStep
          number={2}
          title={modelReady ? "Chat model ready" : "Download a chat model"}
          done={modelReady}
          current={current === "model"}
          detail={
            modelReady
              ? `${active?.name ?? "Your chat model"} runs on this computer.`
              : recommended
                ? `${recommended.name} is recommended · ${gigabytes(recommended.size_bytes)} download.`
                : "Download a chat model to start asking."
          }
          action={
            computerChecked && !modelReady
              ? {
                  label: downloadStarted ? "View download" : "Choose a model",
                  onClick: onOpenModels,
                  primary: true,
                }
              : undefined
          }
        />
        <SetupStep
          number={3}
          title={fileCount > 0 ? "Documents added" : "Add your documents"}
          done={fileCount > 0}
          current={current === "documents"}
          detail={
            fileCount > 0
              ? `${fileCount} ${fileCount === 1 ? "file" : "files"} in your library.`
              : "PDF, Word, Markdown or TXT. Add files while your model downloads."
          }
          action={
            fileCount === 0
              ? {
                  label: "Add documents",
                  onClick: onOpenLibrary,
                  primary: computerChecked && modelReady,
                }
              : undefined
          }
        />
      </ol>
    </section>
  );
}

interface SetupStepProps {
  number: number;
  title: string;
  detail: string;
  done: boolean;
  current: boolean;
  action?: { label: string; onClick: () => void; primary: boolean };
}

function SetupStep({ number, title, detail, done, current, action }: SetupStepProps) {
  return (
    <li className={done ? "setup-step is-done" : "setup-step"} aria-current={current ? "step" : undefined}>
      <span className="setup-step-marker" aria-hidden="true">
        {done ? <Icon name="check" size={16} /> : number}
      </span>
      <div className="setup-step-copy">
        <h2>
          {title}
          {done && <span className="sr-only">: complete</span>}
        </h2>
        <p>{detail}</p>
      </div>
      {action && (
        <button
          type="button"
          className={action.primary ? "btn btn-sm btn-primary" : "btn btn-sm"}
          onClick={action.onClick}
        >
          {action.label}
        </button>
      )}
    </li>
  );
}
