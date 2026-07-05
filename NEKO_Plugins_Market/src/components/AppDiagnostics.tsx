import { useEffect } from "react";
import { installGlobalErrorHandlers, reloadForStaleAssets } from "@/lib/error-reporting";

export function AppDiagnostics() {
  useEffect(() => {
    installGlobalErrorHandlers();

    const handlePreloadError = (event: Event) => {
      event.preventDefault();
      reloadForStaleAssets("vite:preloadError");
    };

    window.addEventListener("vite:preloadError", handlePreloadError);
    return () => {
      window.removeEventListener("vite:preloadError", handlePreloadError);
    };
  }, []);

  return null;
}
