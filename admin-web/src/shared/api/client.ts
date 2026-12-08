const API_BASE = import.meta.env.VITE_API_BASE ?? "/api/v1";

export type TokenResponse = {
  access_token: string;
  token_type: string;
  role: "admin" | "instructor" | "student";
  expires_in: number;
};

export type ExamSummary = {
  id: string;
  title: string;
  status: string;
  duration_minutes: number;
  proctoring_profile_id: string | null;
  pass_percent?: number;
};

export type ExamDetail = ExamSummary & {
  instructions: string;
  question_count: number;
};

export type QuestionAdmin = {
  id: string;
  prompt: string;
  choices: string[];
  correct_index: number;
  order_index: number;
  points: number;
};

export type ProctoringProfile = {
  id: string;
  name: string;
  strictness: "low" | "medium" | "high" | "lockdown";
  warn_threshold: number;
  flag_threshold: number;
  terminate_threshold: number;
  require_android_camera: boolean;
  blacklist_apps_csv: string;
};

export type EvidenceFrame = {
  event_id: string;
  captured_at: string;
  source: "primary_webcam" | "android_camera" | "screen";
  gesture_label: string;
  plain_language: string;
  severity: number;
  image_data_uri: string;
};

export type IntegrityReport = {
  session_id: string;
  student_name: string;
  student_email: string;
  exam_title: string;
  status: string;
  cheating_probability: number;
  flags: string[];
  event_count: number;
  timeline: Array<Record<string, unknown>>;
  evidence: EvidenceFrame[];
  summary_plain: string;
  quiz_score?: number;
  quiz_max_score?: number;
  quiz_percent?: number;
  quiz_result?: string;
  result_source?: string;
  pass_percent?: number;
};

export type AttemptSummary = {
  session_id: string;
  student_name: string;
  student_email: string;
  exam_title: string;
  status: string;
  started_at: string;
  last_risk_score: number;
  android_paired: boolean;
  event_count: number;
  evidence_count: number;
  flagged: boolean;
  quiz_score?: number;
  quiz_max_score?: number;
  quiz_percent?: number;
  quiz_result?: string;
  result_source?: string;
  pass_percent?: number;
};

export type StudentAccount = {
  id: string;
  email: string;
  full_name: string;
  role: string;
  created_at?: string | null;
};

type RequestOpts = RequestInit & { signal?: AbortSignal };

function authHeaders(): HeadersInit {
  const token = localStorage.getItem("iq_token");
  return token ? { Authorization: `Bearer ${token}` } : {};
}

function friendlyError(status: number, body: string): string {
  try {
    const parsed = JSON.parse(body) as { detail?: unknown };
    if (typeof parsed.detail === "string") return parsed.detail;
    if (Array.isArray(parsed.detail) && parsed.detail[0]?.msg) {
      return String(parsed.detail[0].msg);
    }
  } catch {
    /* raw */
  }
  if (status === 401) return "Wrong email/password, or your session expired. Please sign in again.";
  if (status === 403) return "You do not have permission for this action.";
  if (status === 404) return "We could not find that item.";
  return body || `Something went wrong (${status}).`;
}

async function request<T>(path: string, init?: RequestOpts): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      ...authHeaders(),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    throw new Error(friendlyError(res.status, await res.text()));
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  health: (signal?: AbortSignal) =>
    request<{ status: string; service: string; version: string }>("/health", { signal }),
  login: (email: string, password: string, signal?: AbortSignal) =>
    request<TokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
      signal,
    }),
  listExams: (signal?: AbortSignal) => request<ExamSummary[]>("/exams", { signal }),
  createExam: (
    body: {
      title: string;
      duration_minutes: number;
      instructions?: string;
      proctoring_profile_id?: string | null;
      pass_percent?: number;
    },
    signal?: AbortSignal,
  ) =>
    request<ExamSummary>("/exams", {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  getExam: (examId: string, signal?: AbortSignal) =>
    request<ExamDetail>(`/exams/${examId}`, { signal }),
  updateExam: (
    examId: string,
    body: Partial<{
      title: string;
      duration_minutes: number;
      instructions: string;
      proctoring_profile_id: string | null;
      pass_percent: number;
    }>,
    signal?: AbortSignal,
  ) =>
    request<ExamDetail>(`/exams/${examId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
      signal,
    }),
  listQuestions: (examId: string, signal?: AbortSignal) =>
    request<QuestionAdmin[]>(`/exams/${examId}/questions`, { signal }),
  createQuestion: (
    examId: string,
    body: {
      prompt: string;
      choices: string[];
      correct_index: number;
      points?: number;
    },
    signal?: AbortSignal,
  ) =>
    request<QuestionAdmin>(`/exams/${examId}/questions`, {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  deleteQuestion: (examId: string, questionId: string, signal?: AbortSignal) =>
    request<void>(`/exams/${examId}/questions/${questionId}`, { method: "DELETE", signal }),
  updateQuestion: (
    examId: string,
    questionId: string,
    body: {
      prompt: string;
      choices: string[];
      correct_index: number;
      points?: number;
    },
    signal?: AbortSignal,
  ) =>
    request<QuestionAdmin>(`/exams/${examId}/questions/${questionId}`, {
      method: "PUT",
      body: JSON.stringify(body),
      signal,
    }),
  publishExam: (examId: string, signal?: AbortSignal) =>
    request<ExamSummary>(`/exams/${examId}/publish`, { method: "POST", signal }),
  listProctoringProfiles: (signal?: AbortSignal) =>
    request<ProctoringProfile[]>("/proctoring-profiles", { signal }),
  createProctoringProfile: (body: Omit<ProctoringProfile, "id">, signal?: AbortSignal) =>
    request<ProctoringProfile>("/proctoring-profiles", {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  updateProctoringProfile: (
    profileId: string,
    body: Omit<ProctoringProfile, "id">,
    signal?: AbortSignal,
  ) =>
    request<ProctoringProfile>(`/proctoring-profiles/${profileId}`, {
      method: "PUT",
      body: JSON.stringify(body),
      signal,
    }),
  listAttempts: (signal?: AbortSignal) =>
    request<AttemptSummary[]>("/sessions/attempts", { signal }),
  clearAllAttempts: (signal?: AbortSignal) =>
    request<{ ok: boolean }>("/sessions/attempts", { method: "DELETE", signal }),
  clearAttempt: (sessionId: string, signal?: AbortSignal) =>
    request<{ ok: boolean }>(`/sessions/attempts/${sessionId}`, {
      method: "DELETE",
      signal,
    }),
  listStudents: (signal?: AbortSignal) =>
    request<StudentAccount[]>("/users", { signal }),
  createStudent: (
    body: { email: string; full_name: string; password: string },
    signal?: AbortSignal,
  ) =>
    request<StudentAccount>("/users", {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
  deleteStudent: (userId: string, signal?: AbortSignal) =>
    request<void>(`/users/${userId}`, { method: "DELETE", signal }),
  getReport: (sessionId: string, signal?: AbortSignal) =>
    request<IntegrityReport>(`/reports/sessions/${sessionId}`, { signal }),
  setAttemptResult: (
    sessionId: string,
    body: { result: "pass" | "fail"; reason?: string },
    signal?: AbortSignal,
  ) =>
    request<{
      session_id: string;
      quiz_result: string;
      result_source: string;
      quiz_percent: number;
      pass_percent: number;
    }>(`/sessions/${sessionId}/result`, {
      method: "POST",
      body: JSON.stringify(body),
      signal,
    }),
};

export function resultLabel(result?: string): string {
  if (result === "pass") return "Pass";
  if (result === "fail") return "Fail";
  return "";
}

export function riskLabel(score: number): string {
  if (score >= 0.65) return "High";
  if (score >= 0.4) return "Review";
  return "OK";
}

export function sourceLabel(source: string): string {
  if (source === "android_camera") return "Phone";
  if (source === "screen") return "Screen";
  return "Webcam";
}

export function formatWhen(iso: string): string {
  try {
    return new Date(iso).toLocaleString(undefined, {
      dateStyle: "medium",
      timeStyle: "short",
    });
  } catch {
    return iso;
  }
}

/** Clock time only — for compact alert lists. */
export function formatTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString(undefined, {
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

/** Short, simple admin summary even if the API still returns old long text. */
export function shortSummary(
  _text: string,
  opts: { pct: number; photoCount: number; flags: string[] },
): string {
  const photos = opts.photoCount;
  const flagBits: string[] = [];
  for (const f of opts.flags) {
    const fl = f.toLowerCase();
    if (fl.includes("phone") || fl.includes("android") || fl.includes("no_face")) {
      flagBits.push("phone");
    } else if (fl.includes("app")) {
      flagBits.push("blocked app");
    } else if (fl.includes("face") || fl.includes("gaze") || fl.includes("gesture")) {
      flagBits.push("face");
    }
  }
  const warnings = [...new Set(flagBits)].join(", ");
  if (opts.pct < 35 && opts.flags.length === 0 && photos === 0) {
    return "No strong cheating signs. You can accept the score.";
  }
  if (opts.pct < 65) {
    return `Check the ${photos} photo(s)${warnings ? ` — ${warnings}` : ""}. Then decide.`;
  }
  return `High risk. Review the ${photos} photo(s)${warnings ? ` (${warnings})` : ""} before accepting.`;
}

const APP_NICE: Record<string, string> = {
  msedge: "Edge",
  chrome: "Chrome",
  firefox: "Firefox",
  brave: "Brave",
  notepad: "Notepad",
  discord: "Discord",
  code: "VS Code",
  cursor: "Cursor",
};

export function shortEventText(text: string): string {
  const t = (text || "").trim().replace(/\s+/g, " ");
  const low = t.toLowerCase();

  const blocked = t.match(/blocked app[^:]*:\s*([a-z0-9._-]+)/i);
  if (blocked) {
    const raw = blocked[1].replace(/\.exe$/i, "").toLowerCase();
    return `Blocked app (${APP_NICE[raw] || raw})`;
  }
  if (low.includes("left the") && (low.includes("app") || low.includes("page"))) {
    return "Left phone camera app";
  }
  if (low.includes("lockdown") || low.includes("closed blocked") || low.includes("app_lock")) {
    return "Apps locked for exam";
  }
  if (low.includes("phone") && (low.includes("moved") || low.includes("cover"))) {
    return "Phone moved or covered";
  }
  if (low.includes("phone") && (low.includes("disconnect") || low.includes("lost"))) {
    return "Phone camera lost";
  }
  if (low.includes("phone") && low.includes("paired")) return "Phone paired";
  if (low.includes("screen") && (low.includes("snapshot") || low.includes("capture"))) {
    return "Screen snapshot";
  }
  if (low.includes("blocked") || low.includes("prohibited") || low.includes("flagged app")) {
    return "Blocked app";
  }
  if (low.includes("looked away")) return "Looked away";
  if (low.includes("more than one") || low.includes("second face")) return "Extra face on camera";
  if (low.includes("no face")) return "No face on camera";
  if (low.includes("photo saved for admin")) {
    const cleaned = t.replace(/\.?\s*Photo saved for admin\.?/gi, "").trim();
    if (cleaned) return shortEventText(cleaned);
    return "Photo saved";
  }
  if (t.length > 56) return `${t.slice(0, 53)}…`;
  return t || "Alert";
}

export function displayStudentName(name: string): string {
  const n = (name || "").trim();
  if (!n || n.toLowerCase() === "demo student" || n.toLowerCase() === "student") {
    return "Student (name not typed)";
  }
  return n;
}
