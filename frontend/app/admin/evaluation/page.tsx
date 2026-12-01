"use client";
import { useState, useRef, useEffect, useCallback } from "react";
import { MetricCard } from "./MetricCard";
import { ConfusionMatrix } from "./ConfusionMatrix";
import { PerformanceScorecard } from "./PerformanceScorecard";

interface EvaluationData {
  modelVersion: string;
  evaluationDate: string;
  accuracy: number;
  precision: number;
  recall: number;
  f1_score: number;
  confusionMatrixUrl?: string;
}

interface EvaluationStatus {
  is_evaluating: boolean;
  progress: number;
  message: string;
  status: string;
}

const Page = () => {
  const [data, setData] = useState<EvaluationData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Evaluation tracking
  const [isRunningEval, setIsRunningEval] = useState(false);
  const [evalProgress, setEvalProgress] = useState(0);
  const [evalMessage, setEvalMessage] = useState("");
  const [evalError, setEvalError] = useState<string | null>(null);
  const pollingIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const errorCountRef = useRef(0);
  const MAX_ERRORS = 3; // Stop polling after 3 consecutive errors

  // Fetch latest evaluation report
  const fetchLatestEvaluation = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_BASE_URL}/admin/model/evaluation/latest`,
        {
          method: "GET",
          credentials: "include",
        },
      );

      if (!response.ok) {
        let errorMessage = `Failed to fetch evaluation: ${response.status}`;
        try {
          const errorData = await response.json();
          errorMessage = errorData.detail || errorMessage;
        } catch {
          errorMessage += ` ${response.statusText}`;
        }
        throw new Error(errorMessage);
      }

      const evaluationData: EvaluationData = await response.json();
      setData(evaluationData);

      console.log("✓ Evaluation data loaded successfully:", evaluationData);
    } catch (err) {
      console.error("Error fetching evaluation:", err);
      setError(
        err instanceof Error
          ? err.message
          : "Failed to fetch evaluation report",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  // Get evaluation status and update progress bar
  const pollEvaluationStatus = useCallback(async () => {
    try {
      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_BASE_URL}/admin/model/evaluation/status`,
        {
          method: "GET",
          credentials: "include",
        },
      );

      if (!response.ok) {
        throw new Error(`Failed to fetch status: ${response.status}`);
      }

      const status: EvaluationStatus = await response.json();

      // Reset error count on successful fetch
      errorCountRef.current = 0;

      setEvalProgress(status.progress);
      setEvalMessage(status.message);

      // If evaluation is complete, stop polling and fetch the latest results
      if (status.status === "completed") {
        if (pollingIntervalRef.current) {
          // Clear the polling interval
          clearInterval(pollingIntervalRef.current);
          pollingIntervalRef.current = null;
        }

        // Stop showing evaluation spinner
        setIsRunningEval(false);

        // Fetch latest evaluation results
        setTimeout(() => fetchLatestEvaluation(), 500);
        return;
      }

      // If evaluation fails, stop polling and show error message
      if (status.status === "failed") {
        if (pollingIntervalRef.current) {
          clearInterval(pollingIntervalRef.current);
          pollingIntervalRef.current = null;
        }

        setIsRunningEval(false);
        setEvalError("Evaluation failed. Check logs.");
      }
    } catch (err) {
      console.error("Error polling evaluation status:", err);
      errorCountRef.current += 1;

      // Stop polling after too many errors
      if (errorCountRef.current >= MAX_ERRORS) {
        console.error(
          `Stopping evaluation polling after ${MAX_ERRORS} consecutive errors`,
        );
        setEvalError(
          err instanceof Error ? err.message : "Polling failed too many times",
        );
        setIsRunningEval(false);

        if (pollingIntervalRef.current) {
          clearInterval(pollingIntervalRef.current);
          pollingIntervalRef.current = null;
        }
      }
    }
  }, [fetchLatestEvaluation]);

  // Handle Run Evaluation button click
  const handleRunEvaluation = async () => {
    // Prevent duplicate starts if frontend already thinks it's running
    if (isRunningEval || pollingIntervalRef.current) return;

    setEvalError(null);
    setEvalProgress(0);
    setEvalMessage("Starting evaluation...");

    try {
      // Check backend status first to avoid duplicate jobs
      const statusResp = await fetch(
        `${process.env.NEXT_PUBLIC_API_BASE_URL}/admin/model/evaluation/status`,
        {
          method: "GET",
          credentials: "include",
        },
      );
      // If backend is already running evaluation, resume polling instead of starting a new one
      if (statusResp.ok) {
        const status: EvaluationStatus = await statusResp.json();
        if (status.is_evaluating) {
          // Backend already running evaluation
          setIsRunningEval(true);
          setEvalProgress(status.progress);
          setEvalMessage(status.message || "Resuming evaluation...");
          errorCountRef.current = 0;
          // Poll immediately and start interval if not present
          await pollEvaluationStatus();
          if (!pollingIntervalRef.current) {
            pollingIntervalRef.current = setInterval(
              pollEvaluationStatus,
              3000,
            );
          }
          return;
        }
      }

      // Trigger evaluation if not already running
      setIsRunningEval(true);

      const response = await fetch(
        `${process.env.NEXT_PUBLIC_API_BASE_URL}/admin/model/evaluate`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          credentials: "include",
        },
      );

      if (!response.ok) {
        let errorMessage = `Failed to start evaluation: ${response.status}`;
        try {
          const errorData = await response.json();
          errorMessage = errorData.detail || errorMessage;
        } catch {
          errorMessage += ` ${response.statusText}`;
        }
        throw new Error(errorMessage);
      }

      // Start polling for status updates
      console.log("✓ Evaluation started, polling for progress...");
      await pollEvaluationStatus();
      if (!pollingIntervalRef.current) {
        pollingIntervalRef.current = setInterval(() => {
          pollEvaluationStatus();
        }, 3000); // Poll every 3 seconds
      }
    } catch (err) {
      console.error("Error starting evaluation:", err);
      setEvalError(
        err instanceof Error ? err.message : "Failed to start evaluation",
      );
      setIsRunningEval(false);
    }
  };

  // Restore evaluation state on mount and cleanup polling on unmount
  useEffect(() => {
    const restoreStatus = async () => {
      try {
        // Client status check
        const res = await fetch(
          `${process.env.NEXT_PUBLIC_API_BASE_URL}/admin/model/evaluation/status`,
          { method: "GET", credentials: "include" },
        );

        if (!res.ok) return;

        const status: EvaluationStatus = await res.json();

        if (status.is_evaluating) {
          setIsRunningEval(true);
          setEvalProgress(status.progress);
          setEvalMessage(status.message || "Resuming evaluation...");
          errorCountRef.current = 0;

          // Poll immediately and ensure a single interval is set
          await pollEvaluationStatus();
          if (!pollingIntervalRef.current) {
            pollingIntervalRef.current = setInterval(
              pollEvaluationStatus,
              3000,
            );
          }
        }
      } catch (e) {
        console.warn("Failed to restore evaluation status", e);
      }
    };

    restoreStatus();
    // Cleanup polling on unmount to prevent memory leaks
    return () => {
      if (pollingIntervalRef.current) {
        clearInterval(pollingIntervalRef.current);
        pollingIntervalRef.current = null;
      }
    };
  }, [pollEvaluationStatus]);

  return (
    <div className="relative min-h-screen overflow-hidden bg-linear-to-br from-slate-50 via-white to-emerald-50 text-slate-900 font-sans py-12 sm:py-16 lg:py-24 animate-page-enter">
      <div className="pointer-events-none absolute -top-24 left-0 h-72 w-72 rounded-full bg-emerald-200/25 blur-3xl animate-soft-float" />
      <div className="pointer-events-none absolute right-0 top-24 h-80 w-80 rounded-full bg-blue-200/20 blur-3xl animate-soft-float [animation-delay:1000ms]" />
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 relative z-10">
        {/* Header */}
        <div className="text-center space-y-4 mb-12 animate-fade-in-up">
          <h1 className="text-3xl sm:text-4xl md:text-5xl font-black tracking-tight bg-clip-text text-transparent bg-linear-to-r from-slate-900 via-emerald-600 to-slate-900">
            Model Evaluation
          </h1>
          <p className="text-base sm:text-lg text-slate-600 max-w-2xl mx-auto leading-relaxed">
            Comprehensive evaluation metrics and performance analysis for your
            waste classification model
          </p>

          {/* Fetch and Run Buttons */}
          <div className="flex flex-col items-center gap-4 mt-10 animate-fade-in-up [animation-delay:100ms]">
            <div className="flex flex-col sm:flex-row gap-3 flex-wrap justify-center w-full">
              <button
                onClick={fetchLatestEvaluation}
                disabled={loading || isRunningEval}
                className="group relative px-6 py-2.5 bg-linear-to-r from-emerald-600 to-emerald-700 text-white font-semibold rounded-lg hover:shadow-lg disabled:bg-slate-400 disabled:cursor-not-allowed transition-all duration-300 transform hover:scale-105 disabled:hover:scale-100 flex items-center gap-2 text-sm"
              >
                <span className="text-lg">📊</span>
                {loading ? (
                  <>
                    <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                    Fetching Report...
                  </>
                ) : (
                  <>Get Latest Report</>
                )}
                <div className="absolute inset-0 rounded-xl bg-white opacity-0 group-hover:opacity-10 transition-opacity duration-300" />
              </button>

              <button
                onClick={handleRunEvaluation}
                disabled={isRunningEval || loading}
                className="group relative px-6 py-2.5 bg-linear-to-r from-blue-600 to-blue-700 text-white font-semibold rounded-lg hover:shadow-lg disabled:bg-slate-400 disabled:cursor-not-allowed transition-all duration-300 transform hover:scale-105 disabled:hover:scale-100 flex items-center gap-2 text-sm"
              >
                <span className="text-lg">⚙️</span>
                {isRunningEval ? (
                  <>
                    <div className="w-4 h-4 border-2 border-white border-t-transparent rounded-full animate-spin" />
                    Running...
                  </>
                ) : (
                  <>Run Evaluation</>
                )}
                <div className="absolute inset-0 rounded-xl bg-white opacity-0 group-hover:opacity-10 transition-opacity duration-300" />
              </button>
            </div>

            {/* Fetch Status */}
            {loading && (
              <div className="w-full max-w-md bg-white rounded-lg p-4 border border-slate-200 shadow-md animate-fade-in-up">
                <p className="text-xs font-semibold text-slate-700 flex items-center gap-2">
                  <span className="inline-block h-3 w-3 rounded-full border-2 border-emerald-600 border-t-transparent animate-spin" />
                  Loading evaluation report
                </p>
              </div>
            )}

            {/* Evaluation Progress Bar */}
            {isRunningEval && (
              <div className="w-full max-w-md bg-white rounded-lg p-4 border border-slate-200 shadow-md animate-fade-in-up">
                <p className="text-xs font-semibold text-slate-700 mb-3">
                  Evaluation in Progress
                </p>
                <div className="w-full h-2 bg-slate-100 rounded-full overflow-hidden">
                  <div
                    className="h-full bg-linear-to-r from-blue-500 to-blue-600 rounded-full transition-all duration-300 shadow-lg"
                    style={{ width: `${evalProgress}%` }}
                  />
                </div>
                <p className="text-xs text-slate-600 mt-2 text-center font-medium">
                  {Math.round(evalProgress)}% — {evalMessage}
                </p>
              </div>
            )}

            {/* Fetch Error Message */}
            {error && (
              <div className="w-full max-w-md bg-red-50 border-2 border-red-200 rounded-lg p-4 shadow-md animate-fade-in-up">
                <p className="text-xs font-semibold text-red-700 mb-2 flex items-center gap-2">
                  <span className="text-base">⚠️</span> Error
                </p>
                <p className="text-xs text-red-700 mb-2">{error}</p>
                {error.includes("No evaluation results") && (
                  <p className="text-xs text-red-600 bg-red-100 rounded-lg p-2 border-l-4 border-red-400">
                    💡 <strong>Tip:</strong> Click the &quot;Run
                    Evaluation&quot; button to generate evaluation results.
                  </p>
                )}
              </div>
            )}

            {/* Evaluation Error Message */}
            {evalError && (
              <div className="w-full max-w-md bg-red-50 border-2 border-red-200 rounded-lg p-4 shadow-md animate-fade-in-up">
                <p className="text-xs font-semibold text-red-700 mb-2 flex items-center gap-2">
                  <span className="text-base">⚠️</span> Evaluation Error
                </p>
                <p className="text-xs text-red-700">{evalError}</p>
              </div>
            )}

            {/* Success Message */}
            {data && !loading && (
              <div className="w-full max-w-md bg-linear-to-r from-emerald-50 to-teal-50 border-2 border-emerald-200 rounded-lg p-4 shadow-md animate-fade-in-up">
                <p className="text-xs text-emerald-700 flex items-center gap-2">
                  <span className="text-base">✅</span>
                  <span>
                    Report loaded successfully on{" "}
                    <span className="font-bold text-slate-900">
                      {new Date(data.evaluationDate).toLocaleString("en-US", {
                        day: "numeric",
                        month: "short",
                        year: "numeric",
                        hour: "numeric",
                        minute: "2-digit",
                        hour12: true,
                      })}
                    </span>
                  </span>
                </p>
              </div>
            )}
          </div>
        </div>

        {/* Empty State (Before First Report) */}
        {!data && !loading && !isRunningEval && !error && !evalError && (
          <div className="mt-6 min-h-[46vh] flex items-center justify-center animate-fade-in-up [animation-delay:140ms]">
            <div className="w-full max-w-2xl text-center rounded-2xl border border-slate-200 bg-white/90 backdrop-blur-sm shadow-xl p-8 sm:p-10">
              <div className="mx-auto mb-4 h-14 w-14 rounded-2xl bg-linear-to-br from-emerald-100 to-blue-100 flex items-center justify-center text-2xl">
                📈
              </div>
              <h2 className="text-2xl sm:text-3xl font-extrabold tracking-tight text-slate-900">
                No Evaluation Report Yet
              </h2>
              <p className="mt-3 text-sm sm:text-base text-slate-600 leading-relaxed max-w-xl mx-auto">
                Start by running a model evaluation, or fetch your latest report
                if one already exists. Your metrics and confusion matrix will
                appear here automatically.
              </p>
              <div className="mt-6 inline-flex items-center gap-2 rounded-full bg-emerald-50 px-4 py-2 border border-emerald-100 text-emerald-700 text-sm font-semibold">
                Tip: Click{" "}
                <span className="text-slate-900">Run Evaluation</span>
                to generate a new report.
              </div>
            </div>
          </div>
        )}

        {/* Metrics Grid */}
        {data && (
          <div className="space-y-8 mt-10 animate-fade-in-up [animation-delay:150ms]">
            <div className="relative">
              <div className="absolute inset-0 bg-linear-to-r from-emerald-200 to-blue-200 rounded-xl blur-lg opacity-20" />
              <div className="relative grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-5">
                <MetricCard
                  label="Accuracy"
                  value={data.accuracy}
                  icon="✓"
                  color="from-emerald-600 to-emerald-700"
                  bgColor="bg-linear-to-br from-emerald-50 to-emerald-100"
                  borderColor="border-emerald-200"
                  desc="Overall correct predictions"
                />
                <MetricCard
                  label="Precision"
                  value={data.precision}
                  icon="⚡"
                  color="from-blue-600 to-blue-700"
                  bgColor="bg-linear-to-br from-blue-50 to-blue-100"
                  borderColor="border-blue-200"
                  desc="Positive prediction accuracy"
                />
                <MetricCard
                  label="Recall"
                  value={data.recall}
                  icon="🎯"
                  color="from-purple-600 to-purple-700"
                  bgColor="bg-linear-to-br from-purple-50 to-purple-100"
                  borderColor="border-purple-200"
                  desc="True positive detection rate"
                />
                <MetricCard
                  label="F1 Score"
                  value={data.f1_score}
                  icon="⭐"
                  color="from-orange-600 to-orange-700"
                  bgColor="bg-linear-to-br from-orange-50 to-orange-100"
                  borderColor="border-orange-200"
                  desc="Harmonic mean of metrics"
                />
              </div>
            </div>
          </div>
        )}

        {/* Confusion Matrix */}
        {data && (
          <ConfusionMatrix
            cacheKey={data.evaluationDate}
            imageUrl={data.confusionMatrixUrl}
          />
        )}

        {/* Performance Scorecard */}
        {data && (
          <PerformanceScorecard
            accuracy={data.accuracy}
            f1Score={data.f1_score}
          />
        )}
      </div>
    </div>
  );
};

export default Page;
