// 作者: Niles Yang，商用必究
import type {
  Action,
  AskAnswer,
  QTypesView,
  WeakPoint,
  WorksheetInput,
  WorksheetView,
  BankOverview,
  Boot,
  Capabilities,
  Combo,
  ConfirmationRow,
  DecisionPage,
  ExamCatalogue,
  ExamCut,
  ExamDraft,
  ExamPaper,
  ExamPatterns,
  ExploreTopic,
  ExtensionItem,
  ExtensionItemInput,
  ExtensionSite,
  FileRef,
  Health,
  KpDetail,
  KpEdit,
  KpGrade,
  KpMeta,
  LlmSettings,
  LlmSettingsInput,
  MemoryEditInput,
  MemoryInput,
  MemoryItem,
  MemoryPage,
  MistakeBook,
  MistakeEntry,
  MockForm,
  MockRow,
  MockView,
  MistakeStatus,
  OnboardingView,
  PageColumn,
  PageGuides,
  PaperResolveInput,
  PaperReview,
  PapersOverview,
  PaperSummary,
  PaperView,
  ParentOverview,
  Profile,
  ProfileOverview,
  PromotionPreview,
  PromotionResult,
  Question,
  QuestionPage,
  Recommendations,
  ReportView,
  ResolveInput,
  Roadmap,
  Rubric,
  SessionInfo,
  SessionView,
  SourceReading,
  Student,
  StudentInput,
  TestChat,
  TierChangeRow,
  TodayPlan,
  TutorTab,
  UploadedPage,
  UsagePage,
  WeekChange,
  WeeklyRecommendation,
  WeekPlan,
} from "./types";

/** 后端说“你发来的内容它不收”的时候，回的是一串给开发看的英文（哪一项、什么毛病）。
 *  前面添一句人话，孩子知道该干什么；原来的那串留在后面，方便查，也方便转给家长。 */
function notAccepted(detail: unknown): string {
  const rows = Array.isArray(detail) ? detail : [];
  const places = rows
    .map((row) => {
      const loc = (row as { loc?: unknown } | null)?.loc;
      // "body" 是“请求体”的意思，孩子看了没用，不报。
      return Array.isArray(loc)
        ? loc.filter((part) => part !== "body").join(".")
        : "";
    })
    .filter(Boolean);
  const head =
    places.length > 0
      ? `发出去的内容有一处不对（${places.join("、")}）。`
      : "发出去的内容后端不收。";
  return `${head}刷新一下页面再试；还不行，把下面这串发给家长：${JSON.stringify(detail)}`;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  // 上传照片时浏览器自己带文件类型，这里不能再写 application/json。
  const headers: Record<string, string> =
    init.body instanceof FormData ? {} : { "Content-Type": "application/json" };
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      headers: { ...headers, ...init.headers },
    });
  } catch {
    // 连不上后台（多半是启动用的那个窗口被关了）：浏览器只给一句英文“Failed to fetch”，
    // 换成一句人话，和左下角的“后端未启动”对得上。
    throw new Error(
      "连不上后台：启动用的那个窗口可能被关了。重新双击“启动辅导应用.command”，打开以后回到这一页再试。",
    );
  }
  if (!response.ok) {
    let detail = `请求失败（${response.status}）`;
    try {
      const body = await response.json();
      if (body?.detail) {
        detail =
          typeof body.detail === "string"
            ? body.detail
            : notAccepted(body.detail);
      }
    } catch {
      // 后端没有返回可读的错误信息，就用默认文案。
    }
    throw new Error(detail);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  return body === undefined
    ? request<T>(path, { method })
    : request<T>(path, { method, body: JSON.stringify(body) });
}

/** 拼查询串。值为空的项不带，免得后端收到 "undefined"。 */
function query(
  values: Record<string, string | number | null | undefined>,
): string {
  const parts = Object.entries(values).filter(
    ([, value]) => value !== "" && value != null,
  );
  if (parts.length === 0) return "";
  const search = new URLSearchParams();
  for (const [key, value] of parts) search.set(key, String(value));
  return `?${search.toString()}`;
}

export const api = {
  health: () => request<Health>("/system/health"),
  boot: () => request<Boot>("/meta/boot"),
  students: {
    list: () => request<Student[]>("/students"),
    create: (input: StudentInput) => send<Student>("POST", "/students", input),
    update: (
      id: number,
      input: Partial<StudentInput> & {
        share_questions?: boolean;
        /** 哪一科主攻：学科 → 份数（1 到 5）。 */
        subject_weights?: Record<string, number>;
      },
    ) => send<Student>("PATCH", `/students/${id}`, input),
    remove: (id: number) =>
      request<void>(`/students/${id}`, { method: "DELETE" }),
    /** 今天的计划：到期的复习、周计划里定的、报告点名的重点、正在学的、练得少的。 */
    today: (id: number) => request<TodayPlan>(`/students/${id}/today`),
    /** 成长路线图：这一科本年级每个知识点到哪一步了。不说学科就是孩子学的第一科。 */
    roadmap: (id: number, subject = "") =>
      request<Roadmap>(`/students/${id}/roadmap${query({ subject })}`),
    /** 最近的档位变化：每一次升档、降档都有是谁定的、为什么。 */
    tierChanges: (id: number) =>
      request<TierChangeRow[]>(`/students/${id}/tier-changes`),
    /** 升年级之前先看：会变什么、留着什么、开学先补什么。 */
    promotion: (id: number) =>
      request<PromotionPreview>(`/students/${id}/promotion`),
    /** 给孩子升年级：归档上一学年、写衔接报告、换成新年级、重排计划。 */
    promote: (id: number, input: { subjects?: string[]; note?: string }) =>
      send<PromotionResult>("POST", `/students/${id}/promote`, input),
    /** 撤回上一次升年级。升完已经练过的撤不回。 */
    undoPromotion: (id: number) =>
      send<Student>("POST", `/students/${id}/promotion/undo`),
    /** 学科画像：这个孩子学的每一科各多少分。 */
    profileOverview: (id: number) =>
      request<ProfileOverview>(`/students/${id}/profile`),
    /** 学科画像：一科现在什么水平（满分 100 是这个学段拔高拓展的水平）。 */
    profile: (id: number, subject: string) =>
      request<Profile>(`/students/${id}/profile${query({ subject })}`),
    /** 推荐几组可以搭在一起练组合题的知识点。不说学科就是孩子学的第一科。 */
    combos: (id: number, subject = "") =>
      request<Combo[]>(`/students/${id}/combos${query({ subject })}`),
  },
  llm: {
    settings: () => request<LlmSettings>("/settings/llm"),
    saveSettings: (input: LlmSettingsInput) =>
      send<LlmSettings>("PUT", "/settings/llm", input),
    saveKey: (api_key: string) =>
      send<LlmSettings>("PUT", "/settings/llm/key", { api_key }),
    reload: () => send<LlmSettings>("POST", "/settings/llm/reload"),
    probe: () => send<Capabilities>("POST", "/llm/probe"),
    test: () => send<TestChat>("POST", "/llm/test"),
    usage: (studentId?: number | null) =>
      request<UsagePage>(
        `/llm/usage?limit=100${studentId ? `&student_id=${studentId}` : ""}`,
      ),
  },
  kb: {
    meta: (subject: string) => request<KpMeta>(`/kb/meta${query({ subject })}`),
    tree: (subject: string) =>
      request<KpGrade[]>(`/kb/tree${query({ subject })}`),
    point: (id: string) => request<KpDetail>(`/kb/kps/${id}`),
    edit: (id: string, input: KpEdit) =>
      send<KpDetail>("PATCH", `/kb/kps/${id}`, input),
    /** 重新载入一科的数据文件。文件里删掉的知识点退场（retired）；
     * 改过、或者还有记录用到的删不了，留着（stranded）。 */
    load: (subject: string) =>
      send<{
        created: number;
        updated: number;
        kept: number;
        prerequisites: number;
        retired: number;
        stranded: number;
      }>("POST", `/kb/load${query({ subject })}`, {}),
  },
  /** 家长总览：每个孩子今天用了多久、这一周练了多少、有什么在等着家长。 */
  parent: {
    overview: () => request<ParentOverview>("/parent"),
  },
  questions: {
    list: (
      filter: {
        status?: string;
        kp_id?: string;
        tag?: string;
        source?: string;
        tier?: number;
        // public 谁都能用的；private 只留在某个孩子自己题库里的。
        scope?: string;
        student_id?: number;
        subject?: string;
        limit?: number;
      } = {},
    ) => request<QuestionPage>(`/questions${query({ ...filter })}`),
    tags: () => request<BankOverview["tags"]>("/questions/tags"),
    overview: () => request<BankOverview>("/questions/overview"),
    editTags: (id: number, tags: string[]) =>
      send<Question>("PATCH", `/questions/${id}`, { tags }),
    retire: (id: number, reason: string) =>
      send<Question>("POST", `/questions/${id}/retire`, {
        reason,
      }),
  },
  memory: {
    read: (studentId: number) =>
      request<MemoryPage>(`/students/${studentId}/memory`),
    add: (input: MemoryInput) => send<{ id: number }>("POST", "/memory", input),
    edit: (id: number, input: MemoryEditInput) =>
      send<MemoryItem>("PATCH", `/memory/${id}`, input),
    remove: (id: number) =>
      request<void>(`/memory/${id}`, { method: "DELETE" }),
    /** 恢复一条收起来的：重新带给教练。 */
    restore: (id: number) => send<MemoryItem>("POST", `/memory/${id}/restore`),
  },
  sessions: {
    history: (studentId: number) =>
      request<SessionInfo[]>(`/sessions${query({ student_id: studentId })}`),
    view: (id: number) => request<SessionView>(`/sessions/${id}`),
    /** 练习页报一声“孩子还在”：有效作答时长只在报“还在”的那几段里计。回的是练习现在的状态。 */
    present: (id: number, active = true) =>
      send<SessionView>("POST", `/sessions/${id}/presence`, { active }),
    /** 离开练习页、页面切到后台：报一声“走了”。这时页面可能正在关，让浏览器替我们发完。 */
    leave: (id: number) =>
      fetch(`/api/sessions/${id}/presence`, {
        method: "POST",
        keepalive: true,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: false }),
      }).then(
        () => undefined,
        () => undefined,
      ),
    start: (input: {
      student_id: number;
      kp_id?: string;
      /** 组合题：把这几个知识点（同一科，两到三个）串在一道题里出。 */
      kp_ids?: string[];
      /** 哪一科的练习：解题辅导、课外探索要说；按知识点练的由知识点决定。 */
      subject?: string;
      artifact_id?: number | null;
      // 解题辅导：把题目打进来。
      text?: string;
      // 错题复习：把到期的错题一道一道做变式题。
      review?: boolean;
      // 混合盲测：几节的内容混在一起出，题目不说是哪一节的。
      mix?: boolean;
      // 补漏诊断：学过、可还没练过的知识点，每个做一道题。
      diagnose?: boolean;
      // 试卷讲评：卷面上没拿到分的题一道一道讲。
      paper_id?: number;
      // 课外探索：带着 text 里的一个问题来聊，没有题目。
      explore?: boolean;
    }) => send<SessionView>("POST", "/sessions", input),
    act: (id: number, action: Action) =>
      send<SessionView>("POST", `/sessions/${id}/actions`, action),
    end: (id: number) => send<SessionView>("POST", `/sessions/${id}/end`, {}),
    resume: (id: number) =>
      send<SessionView>("POST", `/sessions/${id}/resume`, {}),
    feedback: (id: number, input: { rating: number; note: string }) =>
      send<{ ok: boolean }>("POST", `/sessions/${id}/feedback`, input),
  },
  explore: {
    /** 这个孩子探索过的问题，挂在知识地图上。 */
    topics: (studentId: number) =>
      request<ExploreTopic[]>(`/students/${studentId}/explore`),
    /** 点开探索里的一条材料：链接由后端从库里给，只能出自家长的白名单。 */
    open: (topicId: number, index: number) =>
      send<{ url: string }>("POST", `/explore/${topicId}/open`, { index }),
  },
  extensions: {
    sites: () => request<ExtensionSite[]>("/extensions/sites"),
    addSite: (input: { host: string; name?: string; note?: string }) =>
      send<ExtensionSite>("POST", "/extensions/sites", input),
    removeSite: (id: number) =>
      request<void>(`/extensions/sites/${id}`, { method: "DELETE" }),
    /** 拓展库里的材料。status 不说是全部。 */
    items: (status = "") =>
      request<ExtensionItem[]>(`/extensions/items${query({ status })}`),
    register: (input: ExtensionItemInput) =>
      send<ExtensionItem>("POST", "/extensions/items", input),
    /** 改标题、类型、授权、摘要，或者把正文贴进来。 */
    edit: (
      id: number,
      input: {
        title?: string;
        kind?: string;
        subject?: string;
        license_tag?: string;
        summary?: string;
        text?: string;
      },
    ) => send<ExtensionItem>("PATCH", `/extensions/items/${id}`, input),
    /** 抓这一条的正文，请推荐员写中文摘要、挂知识点。要调模型，慢几秒。 */
    digest: (id: number) =>
      send<ExtensionItem>("POST", `/extensions/items/${id}/digest`, {}),
    approve: (id: number) =>
      send<ExtensionItem>("POST", `/extensions/items/${id}/approve`, {}),
    retire: (id: number, reason: string) =>
      send<ExtensionItem>("POST", `/extensions/items/${id}/retire`, { reason }),
  },
  recommendations: {
    /** 这一周的课外推荐。第一次来可能还在挑：current 是空的，稍后再读一次。 */
    of: (studentId: number) =>
      request<Recommendations>(`/students/${studentId}/recommendations`),
    open: (rowId: number, index: number) =>
      send<{ url: string }>("POST", `/recommendations/${rowId}/open`, {
        index,
      }),
    dismiss: (rowId: number, note = "") =>
      send<WeeklyRecommendation>("POST", `/recommendations/${rowId}/dismiss`, {
        note,
      }),
  },
  confirmations: {
    list: (filter: { student_id?: number; status?: string } = {}) =>
      request<ConfirmationRow[]>(`/confirmations${query(filter)}`),
    resolve: (id: number, input: ResolveInput) =>
      send<SessionView>("POST", `/confirmations/${id}`, input),
    /** 卷子的确认卡：交回核对过的每一道题。 */
    resolvePaper: (id: number, input: PaperResolveInput) =>
      send<PaperView>("POST", `/confirmations/${id}`, input),
  },
  papers: {
    list: (studentId: number) =>
      request<PaperSummary[]>(`/papers${query({ student_id: studentId })}`),
    /** 试卷页最上面那块：要家长动手的卷子、各科到现在的状况、每一次考试。 */
    overview: (studentId: number) =>
      request<PapersOverview>(
        `/papers/overview${query({ student_id: studentId })}`,
      ),
    create: (input: {
      student_id: number;
      artifact_ids: number[];
      /** 哪一科的卷子。 */
      subject?: string;
      title?: string;
      exam_date?: string;
    }) => send<PaperView>("POST", "/papers", input),
    view: (id: number) => request<PaperView>(`/papers/${id}`),
    /** 一份卷子的讲评：还要讲哪几道，讲过的每道题上说了什么。 */
    review: (id: number) => request<PaperReview>(`/papers/${id}/review`),
    update: (
      id: number,
      input: {
        title?: string;
        exam_date?: string;
        total_score?: number | null;
        score?: number | null;
      },
    ) => send<PaperView>("PATCH", `/papers/${id}`, input),
    /** 改入库卷子上一道题的参考解答：讲评和出变式题都以它为准。 */
    correctSolution: (
      id: number,
      itemId: number,
      input: {
        solution_steps: string[];
        final_answer: string;
        key_idea: string;
      },
    ) => send<PaperView>("PATCH", `/papers/${id}/items/${itemId}`, input),
    intake: (id: number, fresh = false) =>
      send<PaperView>("POST", `/papers/${id}/intake`, { fresh }),
    /** 按采分点批过的主观题，改了第二稿再交：再批一遍，两稿都留着（升格）。 */
    revise: (id: number, itemId: number, text: string) =>
      send<{
        ok: boolean;
        reason?: string;
        rubric?: Rubric;
        score_got?: number;
      }>("POST", `/papers/${id}/items/${itemId}/revise`, { text }),
    /** 让验题员解一道题的参考解答（老师判对、录卷时先没解的）。 */
    solve: (id: number, itemId: number) =>
      send<PaperView>("POST", `/papers/${id}/items/${itemId}/solve`),
    remove: (id: number) =>
      request<void>(`/papers/${id}`, { method: "DELETE" }),
    guides: (id: number, page: number) =>
      request<PageGuides>(`/papers/${id}/pages/${page}/guides`),
  },
  help: {
    /** 读一页，看上面有哪几道题。 */
    read: (studentId: number, artifactId: number, subject: string) =>
      send<SourceReading>("POST", "/help/read", {
        student_id: studentId,
        artifact_id: artifactId,
        subject,
      }),
    /** 从这一页上把选中的题裁出来，开一次解题辅导。 */
    start: (input: {
      student_id: number;
      artifact_id: number;
      box: number[];
      /** 哪一科的题。 */
      subject: string;
      // 录入员读出来的题带这两项，后台先把上下沿定位准；自己框的不带。
      number: string;
      head: string;
      uploaded: number[];
    }) => send<SessionView>("POST", "/help/start", input),
    /** 解题辅导开着的几道题（一道题一个标签）各有各的进度。界面隔几秒来取一回。 */
    tabs: (studentId: number) =>
      request<{ tabs: TutorTab[] }>(
        `/help/tabs${query({ student_id: studentId })}`,
      ).then((answer) => answer.tabs),
  },
  onboarding: {
    /** 初始化做到哪一步了。 */
    view: (studentId: number, subject = "") =>
      request<OnboardingView>(
        `/students/${studentId}/onboarding${query({ subject })}`,
      ),
    /** 学校讲到哪了：哪几章学过了、哪一章正在学。 */
    setProgress: (
      studentId: number,
      input: {
        subject?: string;
        chapters: Record<string, string>;
        note?: string;
      },
    ) => send<OnboardingView>("PUT", `/students/${studentId}/progress`, input),
    finish: (studentId: number) =>
      request<OnboardingView>(`/students/${studentId}/onboarding/finish`, {
        method: "POST",
      }),
  },
  mistakes: {
    /** 错题本。status 是在看哪一栏：在复习的、已掌握的、已收起的。 */
    /** 说了 subject 就只看这一科的。 */
    list: (studentId: number, status: MistakeStatus = "open", subject = "") =>
      request<MistakeBook>(
        `/mistakes${query({ student_id: studentId, status, subject })}`,
      ),
    /** 家长把一道错题收起来：不再排复习，记录留着。 */
    retire: (id: number, reason: string) =>
      send<MistakeEntry>("POST", `/mistakes/${id}/retire`, { reason }),
    restore: (id: number) =>
      send<MistakeEntry>("POST", `/mistakes/${id}/restore`, {}),
  },
  reports: {
    list: (studentId: number) =>
      request<ReportView[]>(`/reports${query({ student_id: studentId })}`),
    view: (id: number, studentId?: number) =>
      request<ReportView>(`/reports/${id}${query({ student_id: studentId })}`),
  },
  weeks: {
    /** 一周的计划。不说是哪一周就是这一周（还没有草案就先排一份）。 */
    get: (studentId: number, weekStart?: string) =>
      request<WeekPlan>(
        `/weeks${query({ student_id: studentId, week_start: weekStart })}`,
      ),
    /** 孩子和教练商量这一周怎么练。教练的改动要过代码的规则才落下去。 */
    talk: (id: number, text: string) =>
      send<
        WeekPlan & {
          reply: { reply: string; notes: string[]; refused: string[] };
        }
      >("POST", `/weeks/${id}/talk`, { text }),
    /** 家长直接改几处，不经教练。规则相同。 */
    adjust: (id: number, studentId: number, changes: WeekChange[]) =>
      send<WeekPlan>(
        "POST",
        `/weeks/${id}/adjust${query({ student_id: studentId })}`,
        {
          changes,
        },
      ),
    /** 定了这一周的计划。初中起孩子自己也能定（by 是 "student"）。 */
    confirm: (
      id: number,
      studentId: number,
      note = "",
      by: "parent" | "student" = "parent",
    ) =>
      send<WeekPlan>(
        "POST",
        `/weeks/${id}/confirm${query({ student_id: studentId })}`,
        {
          note,
          by,
        },
      ),
    /** 家长改主意了：定过的计划放回草案。 */
    reopen: (id: number, studentId: number) =>
      send<WeekPlan>(
        "POST",
        `/weeks/${id}/reopen${query({ student_id: studentId })}`,
        {},
      ),
  },
  decisions: (
    filter: {
      student_id?: number;
      role?: string;
      status?: string;
      limit?: number;
    } = {},
  ) => request<DecisionPage>(`/decisions${query(filter)}`),
  worksheets: {
    /** 这一科的薄弱点，最该先练的在前。 */
    weak: (studentId: number, subject: string) =>
      request<WeakPoint[]>(`/students/${studentId}/weak${query({ subject })}`),
    /** 这一科、这个学段能勾的题型（中考的或者高考的）。 */
    types: (studentId: number, subject: string) =>
      request<QTypesView>(`/students/${studentId}/qtypes${query({ subject })}`),
    /** 一个孩子的练习卷，新开的在前。 */
    list: (studentId: number, subject = "") =>
      request<WorksheetView[]>(
        `/worksheets${query({ student_id: studentId, subject })}`,
      ),
    create: (input: WorksheetInput) =>
      send<WorksheetView>("POST", "/worksheets", input),
    get: (id: number) => request<WorksheetView>(`/worksheets/${id}`),
    /** 接着出：没出出来的、还没轮到的重新排队。 */
    resume: (id: number) =>
      send<WorksheetView>("POST", `/worksheets/${id}/resume`, {}),
    /** 做完的练习卷一键回填：每一道题的对错或得分，录成一份卷子入库。 */
    fill: (
      id: number,
      input: {
        items: {
          at: number;
          mark?: "correct" | "partial" | "wrong" | "blank";
          score_full?: number;
          score_got?: number;
          error_type?: string;
          answer_text?: string;
        }[];
        minutes?: number;
        exam_date?: string;
      },
    ) => send<PaperView>("POST", `/worksheets/${id}/fill`, input),
    remove: (id: number) => send<void>("DELETE", `/worksheets/${id}`),
  },
  mocks: {
    /** 开一场之前看的：卷子长什么样、能考哪些章、大概多久多少钱。 */
    form: (studentId: number, subject = "math") =>
      request<MockForm>(
        `/mocks/form${query({ student_id: studentId, subject })}`,
      ),
    /** 一个孩子的模拟考试，新开的在前。 */
    list: (studentId: number, subject = "") =>
      request<MockRow[]>(`/mocks${query({ student_id: studentId, subject })}`),
    /** 开一场模拟考试。题目后台出，拿着编号来看卷子。 */
    create: (input: {
      student_id: number;
      subject: string;
      /** 考哪几章（章的名字）；一个都不给就是全部。 */
      chapters: string[];
      /** 拔高：每一道都高一档。 */
      stretch: boolean;
      /** 押题卷：每一道考什么按真题的排法定，题目照旧新出。 */
      predict: boolean;
    }) => send<MockView>("POST", "/mocks", input),
    get: (id: number) => request<MockView>(`/mocks/${id}`),
    /** 不要这场考试了：卷子和出题的安排一起删，出好的题留在题库里。 */
    remove: (id: number) => send<void>("DELETE", `/mocks/${id}`),
  },
  exams: {
    /** 题库里有哪些科、哪些年的卷子；家长自己收来的卷子放哪。 */
    catalogue: () => request<ExamCatalogue>("/exams/catalogue"),
    /** 题库里的一份卷子。 */
    paper: (subject: string, stage: string, year: number, season = "") =>
      request<ExamPaper>(
        `/exams/paper${query({ subject, stage, year, season })}`,
      ),
    /** 这一科考点的频次和历年卷面的排法。 */
    patterns: (subject: string, stage: string) =>
      request<ExamPatterns>(`/exams/patterns${query({ subject, stage })}`),
    /** 贴进来的一份卷子切成了什么样。只看，不存。 */
    split: (draft: ExamDraft) => send<ExamCut>("POST", "/exams/split", draft),
    /** 切开的卷子存进题库。同一年同一科同一份，这份顶替原来的。 */
    add: (draft: ExamDraft) =>
      send<{ file: string; paper: ExamPaper }>("POST", "/exams/papers", draft),
  },
  usage: {
    /** 问怎么用：家长问一句这个应用怎么用。接着上一段问就带上那段对话的编号。 */
    ask: (text: string, threadId = "") =>
      send<AskAnswer>("POST", "/usage/ask", { text, thread_id: threadId }),
  },
  mobile: {
    info: () => request<{ url: string; lan: boolean }>("/mobile/info"),
    renew: () => send<{ url: string; lan: boolean }>("POST", "/mobile/renew"),
    inbox: () =>
      request<{ name: string; url: string; at: number }[]>("/mobile/inbox"),
    /** 把手机传来的照片取成 File，走原来的上传流程；取走后收件箱里删掉。 */
    take: async (name: string): Promise<File> => {
      const response = await fetch(`/api/mobile/inbox/${name}`);
      if (!response.ok) throw new Error("这张照片取不回来");
      const blob = await response.blob();
      await fetch(`/api/mobile/inbox/${name}`, { method: "DELETE" });
      return new File([blob], name, { type: blob.type || "image/jpeg" });
    },
  },
  files: {
    upload: (
      studentId: number,
      kind: "question_photo" | "work_photo" | "paper_page",
      file: File,
    ) => {
      const form = new FormData();
      form.set("student_id", String(studentId));
      form.set("kind", kind);
      form.set("file", file);
      return request<FileRef>("/files", { method: "POST", body: form });
    },
    /** 上传一个文件并拆成页：图片是一页，PDF 每页一页。 */
    uploadPages: (
      studentId: number,
      kind: "paper_page" | "source_page",
      file: File,
    ) => {
      const form = new FormData();
      form.set("student_id", String(studentId));
      form.set("kind", kind);
      form.set("file", file);
      return request<{ pages: UploadedPage[] }>("/files/pages", {
        method: "POST",
        body: form,
      });
    },
    /** 一页上每一栏里行与行之间的空白，拖题目框时照它吸附。 */
    guides: (artifactId: number) =>
      request<{ columns: PageColumn[] }>(`/files/${artifactId}/guides`),
    url: (id: number) => `/api/files/${id}`,
  },
};

export function describeError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
