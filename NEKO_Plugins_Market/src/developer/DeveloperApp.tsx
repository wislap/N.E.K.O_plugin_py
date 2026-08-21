import { Route, Routes } from "react-router-dom";

import { DeveloperShell } from "@/developer/DeveloperShell";
import { DeveloperDashboard } from "@/pages/DeveloperDashboard";
import { DeveloperPlugins } from "@/pages/DeveloperPlugins";
import { MyPlugins } from "@/pages/MyPlugins";

export function DeveloperApp() {
  return (
    <Routes>
      <Route path="/developer/*" element={<DeveloperShell />}>
        <Route index element={<DeveloperDashboard />} />
        <Route path="plugins" element={<DeveloperPlugins />} />
        <Route path="submissions" element={<MyPlugins embedded />} />
      </Route>
    </Routes>
  );
}
