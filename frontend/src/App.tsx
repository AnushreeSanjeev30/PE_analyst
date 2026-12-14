import { Navigate, Route, Routes, useParams } from "react-router-dom";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { AuthProvider } from "./context/AuthContext";
import { AnalysesPage } from "./pages/AnalysesPage";
import { ComparePage } from "./pages/ComparePage";
import { DealWorkspacePage } from "./pages/DealWorkspacePage";
import { DealsPage } from "./pages/DealsPage";
import { DealReportPage } from "./pages/DealReportPage";
import { DocumentDetailPage } from "./pages/DocumentDetailPage";
import { DocumentsPage } from "./pages/DocumentsPage";
import { LoginPage } from "./pages/LoginPage";
import { NewAnalysisPage } from "./pages/NewAnalysisPage";
import { OverviewPage } from "./pages/OverviewPage";
import { RegisterPage } from "./pages/RegisterPage";
import { SensitivityPage } from "./pages/SensitivityPage";

/** The figures page became a tab of the deal workspace; keep old links working. */
function EvidenceRedirect() {
  const { dealId } = useParams<{ dealId: string }>();
  const tab = new URLSearchParams(window.location.search).get("tab") === "discrepancies" ? "discrepancies" : "figures";
  return <Navigate to={`/deals/${dealId}?tab=${tab}`} replace />;
}

function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route
          path="/overview"
          element={
            <ProtectedRoute>
              <OverviewPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/documents"
          element={
            <ProtectedRoute>
              <DocumentsPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/documents/:documentId"
          element={
            <ProtectedRoute>
              <DocumentDetailPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/analysis/new"
          element={
            <ProtectedRoute>
              <NewAnalysisPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/analyses"
          element={
            <ProtectedRoute>
              <AnalysesPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/deals"
          element={
            <ProtectedRoute>
              <DealsPage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/deals/:dealId"
          element={
            <ProtectedRoute>
              <DealWorkspacePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/deals/:dealId/evidence"
          element={<EvidenceRedirect />}
        />
        <Route
          path="/analyses/compare"
          element={
            <ProtectedRoute>
              <ComparePage />
            </ProtectedRoute>
          }
        />
        <Route
          path="/analyses/:analysisId"
          element={
            <ProtectedRoute>
              <DealReportPage />
            </ProtectedRoute>
          }
        />
        <Route path="/analysis/result" element={<Navigate to="/analyses" replace />} />
        <Route
          path="/sensitivity"
          element={
            <ProtectedRoute>
              <SensitivityPage />
            </ProtectedRoute>
          }
        />
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="*" element={<Navigate to="/overview" replace />} />
      </Routes>
    </AuthProvider>
  );
}

export default App;
