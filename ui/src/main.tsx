import { Component, type ReactNode, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { TooltipProvider } from "@/components/ui/tooltip";
import { App } from "./app";
import "./styles.css";

/** Says what to do if the page breaks, instead of leaving it empty. */
class Safe extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false };

  static getDerivedStateFromError() {
    return { broken: true };
  }

  render() {
    if (!this.state.broken) return this.props.children;
    return (
      <main className="mx-auto flex h-full max-w-md flex-col justify-center p-6">
        <h1 className="font-semibold text-2xl tracking-tight">Restart modelgear</h1>
        <p className="mt-2 text-muted-foreground">
          This page could not be shown. An older modelgear may still be running. Press Ctrl+C in the
          terminal where it runs, then run:
        </p>
        <code className="mt-4 rounded-md bg-muted px-3 py-2">uv run modelgear ui</code>
      </main>
    );
  }
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <TooltipProvider>
      <Safe>
        <App />
      </Safe>
    </TooltipProvider>
  </StrictMode>,
);
