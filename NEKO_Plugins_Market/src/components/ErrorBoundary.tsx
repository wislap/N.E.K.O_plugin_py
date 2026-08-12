import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isStaleAssetError, reloadForStaleAssets, reportError } from "@/lib/error-reporting";
import { copy } from "@/i18n";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  errorId?: string;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    if (isStaleAssetError(error) && reloadForStaleAssets("react-error-boundary")) {
      return;
    }

    const report = reportError(error, {
      severity: "fatal",
      title: copy("common:errors.renderTitle"),
      userMessage: copy("common:errors.renderMessage"),
      context: {
        componentStack: errorInfo.componentStack
      }
    });
    this.setState({ errorId: report.id });
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div className="flex min-h-screen items-center justify-center bg-background px-4">
        <div className="max-w-md rounded-lg border bg-card p-6 text-center shadow-lg">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-destructive/10">
            <AlertTriangle className="h-6 w-6 text-destructive" />
          </div>
          <h1 className="text-xl font-semibold">{copy("common:errors.pageError")}</h1>
          <p className="mt-2 text-sm text-muted-foreground">
            {copy("common:errors.refreshInstruction", { errorId: this.state.errorId ?? "UNKNOWN" })}
          </p>
          <Button className="mt-6" onClick={() => window.location.reload()}>
            <RotateCcw className="mr-2 h-4 w-4" />
            {copy("common:errors.refreshPage")}
          </Button>
        </div>
      </div>
    );
  }
}
