// 作者: Niles Yang，商用必究
export interface StageRef {
  id: string;
  name: string;
}

export interface Student {
  id: number;
  name: string;
  nickname: string;
  grade: number;
  grade_label: string;
  stage: StageRef;
  semester: string;
  textbook_editions: Record<string, string>;
  selected_subjects: string[];
  /** 这个孩子学的每一科：档案里选了的；没选就按年级，开了课的都算。 */
  subjects: string[];
  coach_name: string;
  theme_color: string;
  avatar: string;
  onboarding_state: string;
  daily_limit_minutes: number | null;
  /** 这个孩子卷子上的题（家长核过的）要不要放进公共题库。作答不进。 */
  share_questions: boolean;
  /** 主攻学科各几份（1 到 5）：排周计划时那一科多排。没写的是 1。 */
  subject_weights?: Record<string, number>;
  created_at: string;
  /** 要不要提醒家长升年级。高三没有再高的年级，to_grade 就是空的。 */
  promotion: { to_grade: number | null; due: boolean };
}

/** 升年级之前先看的：会变什么、留着什么、开学先补什么。 */
export interface PromotionPreview {
  from_grade: number;
  to_grade: number | null;
  from_label: string;
  to_label: string;
  can: boolean;
  reminding: boolean;
  stage: {
    from: StageChange;
    to: StageChange;
  } | null;
  /** 新开的课：照年级走的自己会加上；名单写死了的要在这里勾。 */
  opening: string[];
  /** 练哪几科是不是家长写死的名单。 */
  pinned: boolean;
  year: {
    since: string;
    sessions: number;
    minutes: number;
    items: number;
    solved: number;
  } | null;
  subjects: {
    id: string;
    name: string;
    topics: number;
    mastered: number;
    shaky: number;
    missing: number;
    bridge: { id: string; name: string; status: string; status_word: string }[];
  }[];
  keeps: { mistakes: number; memory: number; reports: number };
  moves: {
    from_grade: number;
    to_grade: number;
    note: string;
    created_at: string;
  }[];
  /** 上一次升年级还能不能撤回：升完还没练过就撤得回。没升过时 created_at 是空的。 */
  undo: {
    ok: boolean;
    why: string;
    from_grade: number | null;
    to_grade: number | null;
    created_at: string;
  };
}

export interface StageChange {
  id: string;
  name: string;
  session_min: number;
  session_max: number;
  daily_limit: number;
}

export interface PromotionResult {
  move: {
    id: number;
    from_grade: number;
    to_grade: number;
    created_at: string;
  };
  report_id: number;
  student: Student;
}

/** 学科画像里，一科现在的分。还没练过是 null。 */
export interface ProfileSubjectScore {
  subject: string;
  name: string;
  score: number | null;
  /** 这个分在哪一档：“良好”“清北水平”；还没练过是空串。 */
  band: string;
  /** 测到几个知识点。 */
  kps: number;
}

/** 一个孩子学的每一科各多少分，给档案卡片用。 */
export interface ProfileOverview {
  student_id: number;
  subjects: ProfileSubjectScore[];
}

/** 能力六边形的一条边。还看不出来的时候 value 是 null。 */
export interface ProfileFacet {
  id: string;
  name: string;
  value: number | null;
  /** 这一条边是怎么算出来的，一句话，数字都在里面。 */
  note: string;
}

/** 一个里程碑。 */
export interface ProfileMilestone {
  id: string;
  icon: string;
  name: string;
  note: string;
  /** 哪天拿到的；没拿到是 null。 */
  earned: string | null;
  /** 没拿到的，现在到哪一步了：[有了多少, 要多少]。 */
  progress: [number, number] | null;
}

/** 画像分的尺子按学段怎么叫：高中说清北，初中说竞赛拓展。 */
export interface ProfileRuler {
  excellent: string;
  top: string;
  line: string;
}

/** 一科的学科画像：满分 100 分是这个学段拔高拓展的水平（见 ruler）。全由后端按记录算，练完自己会更新。 */
export interface Profile {
  student_id: number;
  subject: string;
  subject_name: string;
  grade: number;
  grade_label: string;
  /** 稳做哪一档的题折多少分，一共六档。 */
  scale: { tier: number; word: string; score: number }[];
  /** 这个尺子怎么叫。后端还没重启时没有，按高中说。 */
  ruler?: ProfileRuler;
  /** 一科的分。还没练过是 null。 */
  score: number | null;
  band: {
    name: string;
    floor: number;
    note: string;
    /** 上一档：叫什么、从几分起、还差多少。已经在最高档是 null。 */
    next: { name: string; floor: number; gap: number } | null;
  } | null;
  /** 练得还少，分数只是初步的。 */
  fresh: boolean;
  coverage: {
    practised: number;
    scope: number;
    scope_word: string;
    inside: number;
    percent: number;
  };
  /** 画像分的三个来历：覆盖率（学过的里练过几成）、深度（练过的现在还站得多高，隔久了往回收）、
   *  保鲜度（练过的里隔得不久的占几成）；overall 是覆盖率 × 深度。后端没重启时没有。 */
  aspects?: {
    coverage: number;
    depth: number;
    freshness: number;
    overall: number;
    practised: number;
    fresh: number;
  };
  /** 思想方法（分类讨论、数形结合……）练得怎么样，哪几种要留意。 */
  methods?: {
    stories: {
      method_id: string;
      name?: string;
      items: number;
      clean: number;
      streak: number;
      top: number;
      day: string;
    }[];
    weak: {
      method_id: string;
      name: string;
      items: number;
      clean: number;
      streak: number;
      top: number;
      day: string;
    }[];
  };
  /** 平时单题用多久：考场配速看得出来个大概。 */
  pacing?: {
    items: number;
    median: number | null;
    quick: number;
    quick_seconds: number;
  };
  facts: {
    sessions: number;
    minutes: number;
    /** 在这里做过的题。 */
    items: number;
    /** 录进来的卷子上的题：分也从它们算，可看不出他是怎么做题的。 */
    paper_items?: number;
    papers: number;
    solved: number;
    clean: number;
    /** 没交就过去的题（空着交、看了解答没做、换掉了、时间到了）。不进分数。 */
    skipped: number;
    days: number;
    since: string | null;
    updated_at: string | null;
  };
  /** 能力六边形的六条边。 */
  facets: ProfileFacet[];
  /** 各板块（练过的只落在一个板块里的，改按章）的分，高的在前。 */
  strands: { name: string; score: number; kps: number }[];
  /** 提分最快的地方。lift 是这一个知识点练上去、一科的平均分能涨多少。 */
  moves: {
    kp_id: string;
    name: string;
    score: number;
    target: number;
    gain: number;
    status: string | null;
    status_word: string;
    attempts: number;
    lift: number;
  }[];
  /** 增长曲线：每过完一天的分。最后一点补到今天，carried 是 true（那天没练，分没变）。 */
  curve: { day: string; score: number; carried?: boolean }[];
  /** 曲线上的记号：哪天升了年级。 */
  marks: { day: string; label: string }[];
  /** 比以前涨了多少。只拿那时已经测到的知识点来比：后来测到新的，总分会变，可那不是进步或退步。 */
  growth: {
    first_day: string;
    first: number;
    /** 刚开始那天测到几个知识点，后来又多测了几个。 */
    kps: number;
    more: number;
    gain: number;
    gain_7: number | null;
    gain_28: number | null;
  } | null;
  milestones: ProfileMilestone[];
  /** 教练的观察：记忆里和这一科练过的知识点对得上的。 */
  notes: {
    id: number;
    kind: string;
    kind_word: string;
    text: string;
    kp_names: string[];
    created_at: string;
  }[];
}

export type StudentInput = Pick<
  Student,
  | "name"
  | "nickname"
  | "grade"
  | "coach_name"
  | "theme_color"
  | "avatar"
  | "daily_limit_minutes"
  | "selected_subjects"
>;

export interface GradeOption {
  value: number;
  label: string;
  name: string;
  stage: StageRef;
}

export interface StageInfo {
  id: string;
  name: string;
  grades: number[];
  session_minutes: { min: number; max: number };
  daily_limit_minutes: number;
  parent_involvement: string;
  report_cadence: string;
  rhythm: string;
  interaction: string;
}

export interface Tier {
  id: number;
  name: string;
  note: string;
}

export interface ErrorType {
  id: string;
  name: string;
}

export interface SubjectRef {
  id: string;
  name: string;
  /** 知识库里有哪几个年级的知识点。空的表示这一科的知识库还没载入。 */
  grades: number[];
  orientation: string;
  difficulty_tiers: Tier[];
  error_types: ErrorType[];
}

export interface Boot {
  version: string;
  grades: GradeOption[];
  stages: StageInfo[];
  subjects: SubjectRef[];
  avatars: string[];
  /** 哪些功能开着（后端还没重启时没有这一项，一律算开着）。 */
  features?: FeatureFlag[];
}

/** 一个能关的功能开着没有：应用文件夹顶层目录里有没有“关闭-某个功能”的文件夹。 */
export interface FeatureFlag {
  id: string;
  name: string;
  what: string;
  on: boolean;
}

export interface Capabilities {
  chat: boolean;
  vision: boolean;
  json_schema: boolean;
  json_object: boolean;
  embedding: boolean;
  thinking: boolean;
  context_window: number | null;
  model: string;
  base_url: string;
  probed_at: string | null;
  is_mock: boolean;
  notes: string[];
}

/** 一个接入口：智谱 GLM、智谱 GLM 编程套餐、DeepSeek。定义在后端（app/entries.py），界面照它列。 */
export interface LlmEntry {
  id: string;
  name: string;
  base_url: string;
  model: string;
  // 这个口的密钥在 backend/.env 里写的变量名。
  key: string;
  note: string;
}

export interface LlmSettings {
  base_url: string;
  model: string;
  embedding_model: string | null;
  context_window: number | null;
  use_mock: boolean;
  mode: string;
  active_provider: string;
  api_key_configured: boolean;
  api_key_source: string | null;
  key_host: string;
  key_variable: string;
  entries: LlmEntry[];
  entry: LlmEntry | null;
  env_file: string;
  capabilities: Capabilities | null;
}

export interface LlmSettingsInput {
  base_url: string;
  model: string;
  embedding_model: string | null;
  context_window: number | null;
  use_mock: boolean;
}

export interface TestChat {
  content: string;
  provider: string;
  model: string;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
}

export interface UsageRow {
  id: number;
  ts: string;
  purpose: string;
  role: string | null;
  student_id: number | null;
  provider: string;
  model: string;
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  latency_ms: number;
  success: boolean;
  error: string | null;
}

export interface UsageTotals {
  calls: number;
  successful: number;
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
}

export interface UsagePage {
  rows: UsageRow[];
  totals: UsageTotals;
}

export interface Health {
  status: string;
  version: string;
  /** 作者和版权声明，左侧栏底部照原样显示。后端还没重启时没有这一栏。 */
  notice?: string;
  active_provider: string;
  is_mock: boolean;
  data_dir: string;
  database: string;
  schema_version: number;
  students: number;
  /** 哪些功能开着。后端还没重启时没有这一栏。 */
  features?: FeatureFlag[];
}

/* ---------- 练习、知识库、记忆 ---------- */

export type SessionStatus = "active" | "waiting" | "paused" | "ended";
export type ItemStatus =
  | "preparing"
  | "confirming"
  | "ready"
  | "grading"
  | "graded"
  | "skipped"
  | "void";
export type Speaker = "coach" | "student" | "system";
export type TurnKind = "message" | "hint" | "solution" | "grading" | "note";

export interface SessionSummary {
  what_practised: string[];
  errors: { kp_id: string; error_type: string }[];
  effective_explanations: string[];
  student_mood: string;
  next_suggestion: string;
  memory_notes: { text: string; kp_id: string }[];
  /** 这次收尾时档位动了的知识点，每一条带着为什么。 */
  moves: { kp_id: string; from: number; to: number; reason?: string }[];
  stats: {
    items: number;
    solved: number;
    top_tier: number;
    /** 解题辅导里进了错题本的题数。练习没有这一项。 */
    mistakes?: number;
    /** 错题复习（和解题辅导里趁热做的类似的题）：交了几道，过关、没过关各几道。别的练习没有这一项。 */
    reviews?: { passed: number; failed: number };
    /** 补漏诊断：稳、不稳、不会各几个知识点。别的练习没有这一项。 */
    diagnosis?: { mastered: number; shaky: number; missing: number };
    /** 试卷讲评：讲了几道、跳过几道。别的练习没有这一项。 */
    paper?: { explained: number; skipped: number; left: number };
    /** 课外探索：聊了什么、记下了几条兴趣。探索没有题目，所以道数都是 0。 */
    explore?: {
      summary: string;
      interests: number;
      picks: number;
      opened: number;
    };
  };
  /** 补漏诊断收尾时写的那份报告。别的练习没有。 */
  report?: number | null;
}

/** 一次档位变化：谁定的、为什么。练习里的每一次调档和收尾时的结算都在。 */
export interface TierChangeRow {
  id: number;
  kp_id: string;
  kp_name: string;
  /** 这个知识点是哪一科的。各科的变化混在一起列。 */
  subject: string;
  subject_name: string;
  from_tier: number;
  to_tier: number;
  reason: string;
  decided_by: string;
  by_word: string;
  session_id: number | null;
  /** 练习里下一道题的档位调整（教练可以调）；false 是练完时按表现定下来的档位。 */
  in_session: boolean;
  created_at: string;
}

/** 推荐的一组组合题：把这几个知识点串在一道题里练。 */
export interface Combo {
  kp_ids: string[];
  names: string[];
  /** 为什么把它们搭在一起。 */
  reason: string;
}

export interface SessionInfo {
  id: number;
  status: SessionStatus;
  mode: string;
  focus_kp_id: string;
  /** 这次围着哪几个知识点转：单独练是一个，组合题是几个，别的练习是空的。 */
  kp_ids: string[];
  /** 这次练习是哪一科的。 */
  subject: string;
  /** 这次练习叫什么：错题复习、试卷讲解。普通的练习是空的。 */
  title: string;
  started_at: string;
  ended_at: string | null;
  end_reason: string;
  summary: SessionSummary | null;
}

/** 解题辅导开着的一道题，标签上要看的（见 TutorWorkspace）：这道题叫什么、走到哪了、谁在等谁。 */
export interface TutorTab {
  id: number;
  subject: string;
  /** 整页里挑出来的叫“第几题”；别的拿题干开头当名字。 */
  title: string;
  /** reading 读题、裁题；confirming 等他确认读得对不对；solving 解题员在想；greeting 教练在说第一句话；
   *  ready 可以讲了；grading 批改中；done 这道题做完了；ended 收掉了。 */
  stage:
    | "reading"
    | "confirming"
    | "solving"
    | "greeting"
    | "ready"
    | "grading"
    | "done"
    | "ended";
  /** 讲解用的图还在后台画。 */
  figure: "wanted" | "drawing" | null;
  /** 最后一句是教练说的：在等他回话。 */
  awaiting: boolean;
  started_at: string;
  /** 此刻谁在想、已经想了几秒；没人想的时候是空的。 */
  seconds: number | null;
}

export interface SessionHead {
  id: number;
  student_id: number;
  status: SessionStatus;
  waiting_for: string;
  mode: string;
  focus_kp_id: string;
  /** 这次围着哪几个知识点转：单独练是一个，组合题是几个，别的练习是空的。 */
  kp_ids: string[];
  /** 这次练习是哪一科的。 */
  subject: string;
  title: string;
  /** 错题复习：做到第几道，后面还有几道到期的。别的练习是 null。 */
  reviews: { index: number; left: number } | null;
  /** 混合盲测：做到第几道，一共几道。别的练习是 null。 */
  mix: { index: number; total: number } | null;
  /** 补漏诊断：做到第几个知识点，后面还有几个。别的练习是 null。 */
  diagnosis: { index: number; left: number } | null;
  /** 试卷讲评：清单和每道题讲到哪了。别的练习是 null。 */
  paper: PaperProgress | null;
  /** 课外探索：问了什么、可以看的材料。别的练习是 null。 */
  explore: ExploreInfo | null;
  /** 从这次练的知识点往下走：先补什么、把这个练熟、接着学什么。
   *  解题辅导要等手上这道题问完才有，收尾以后按这次问过的所有知识点算；没有可去的是 null。 */
  next: NextStep[] | null;
  started_at: string;
  ended_at: string | null;
  end_reason: string;
  elapsed_seconds: number;
  summary: SessionSummary | null;
  feedback_rating: number | null;
  feedback_note: string;
}

/** 从一个知识点往下走的一处去处。前两种点一下就开练；接着学的先到知识地图上看一眼。 */
export interface NextStep {
  /** first 先补不稳的先修；practise 把刚问过的知识点练熟；later 接着学。 */
  kind: "first" | "practise" | "later";
  kp_id: string;
  name: string;
  /** 为什么是它，一句话。 */
  why: string;
  to: "practice" | "map";
}

export interface SessionStudent {
  id: number;
  name: string;
  nickname: string;
  coach_name: string;
  grade_label: string;
  avatar: string;
}

export interface GradingStep {
  index: number;
  text: string;
  correct: boolean;
  issue: string;
}

export interface Grading {
  final_correct: boolean;
  first_error_step: number | null;
  error_type: string;
  error_name: string;
  steps: GradingStep[];
}

export interface Item {
  id: number;
  position: number;
  status: ItemStatus;
  source: string;
  tier: number;
  kp_ids: string[];
  kp_names: string[];
  /** 盲测：没交之前不说这道考哪个知识点（kp_names 是空的），交了才说。 */
  blind: boolean;
  /** 热身题：不是今天的主菜，是隔太久没练的先修，先做一道。 */
  warm: boolean;
  stem: string;
  figure_note: string;
  attempts: number;
  max_hint_level: number;
  /** 这道题配的图，页面上贴着讲到它的那句话摆在对话里（见 ChatFigure）。where 说图存在哪：question 是题库那道题
   *  （练习、练习卷、错题复习），item 是题目卡（解题辅导，学生自己带来的题）。解题辅导的图在后台画：
   *  state 从 drawing 变 ready；画失败了、不要图的，没有这一栏。steps 是解答图分几步，shown 是照他
   *  点到的提示画到了第几步。 */
  figure: {
    where: "question" | "item";
    question_id: number | null;
    item_id: number | null;
    state: "wanted" | "drawing" | "ready";
    need: string;
    steps: number;
    shown: number;
    /** 解答图每一步加了什么（画图员写的一句话），页面把它写在图的旁边。 */
    notes: string[];
  } | null;
  viewed_solution: boolean;
  solution_steps: string[];
  final_answer: string;
  grading: Grading | null;
  question_photo_id: number | null;
  work_photo_id: number | null;
  can_reopen_reading: boolean;
  /** 有没有核对过的参考解答。没有的话，“看解答”看到的是教练自己的讲法。 */
  solution_ready: boolean;
  /** 这道题是从一页上挑出来的（不是单独拍的）：读错了是回去重新挑。 */
  from_page: boolean;
  /** 这是一道复习题时：哪道错题、第几次复习、这次算不算过关（批改之后才有）。 */
  review: ReviewInfo | null;
  /** 这是卷子上的一道题时（讲评）：你当时怎么写的、老师怎么批的。 */
  paper: PaperItemOnCard | null;
  /** 解题辅导：这道题问完了没有（做对了，或者看过解答；趁热做的那道类似的题交过一次就算）。 */
  finished: boolean;
  /** 解题辅导：现在能不能再练一道类似的（这道题在错题本里，复习还没用过）。 */
  variant_allowed: boolean;
  /** 他是自己独立做出来的：没要提示、没看解答。 */
  solved_alone: boolean;
}

/** 一次试卷讲评：卷子叫什么、讲到第几道、清单上每道题的状态。 */
export interface PaperProgress {
  paper_id: number;
  title: string;
  index: number;
  left: number;
  list: { paper_item_id: number; number: string; state: PaperItemState }[];
}

/** 卷子上的一道题在讲评里的状态：还没讲、正在讲、讲完了、跳过了、讲了一半会话就结束了。 */
export type PaperItemState =
  "pending" | "current" | "explained" | "skipped" | "left";

/** 讲评时题目卡上卷面上的情况。 */
export interface PaperItemOnCard {
  paper_item_id: number;
  number: string;
  page: number;
  mark: Mark;
  mark_word: string;
  student_answer: string;
  crop_url: string;
  teacher_comment: string;
  score_full: number | null;
  score_got: number | null;
  error_name: string;
  first_error_step: number | null;
  /** 这道错题还有排着的复习：讲完了能马上做一道变式题。 */
  variant_allowed: boolean;
}

/** 一份卷子的讲评页：还有哪几道要讲，讲过的每道题上说了什么、做了什么变式题。 */
export interface PaperReview {
  paper_id: number;
  title: string;
  todo: {
    paper_item_id: number;
    number: string;
    mark: Mark;
    mark_word: string;
  }[];
  active: number | null;
  sessions: {
    id: number;
    status: SessionStatus;
    started_at: string;
    ended_at: string | null;
    /** 开讲前的几句话：按什么顺序讲、哪道题挪过。 */
    notes: Turn[];
    items: {
      paper_item_id: number;
      number: string;
      state: PaperItemState;
      turns: Turn[];
      variant: {
        id: number;
        stem: string;
        figure_note: string;
        status: ItemStatus;
        grading: Grading | null;
        passed: boolean | null;
        turns: Turn[];
      } | null;
    }[];
  }[];
}

export interface ReviewInfo {
  mistake_id: number;
  origin: string;
  cycle: number;
  sequence: number;
  passed: boolean | null;
}

/* ---------- 错题本、今天的建议 ---------- */

export type MistakeStatus = "open" | "mastered" | "retired";

export interface ReviewSlot {
  sequence: number;
  interval_days: number;
  due_day: string;
  status: "pending" | "done" | "skipped";
  /** 过了没。还没做的是 null。 */
  passed: boolean | null;
}

export interface ReviewRecord {
  cycle: number;
  sequence: number;
  passed: boolean;
  done_at: string | null;
  session_id: number | null;
}

export interface MistakeEntry {
  id: number;
  status: MistakeStatus;
  status_word: string;
  origin: string;
  /** 走哪条复习路线：slip 手误（轻量复核，两轮）、gap 没学会（专项拆解，五轮、变式换外壳）。 */
  lane?: "slip" | "gap" | "";
  lane_word?: string;
  created_at: string;
  /** 哪一科的错题。 */
  subject: string;
  subject_name: string;
  kp_ids: string[];
  kp_names: string[];
  tier: number;
  tier_name: string;
  stem: string;
  error_type: string;
  error_name: string;
  first_error_step: number | null;
  student_answer: string;
  answer_photo_id: number | null;
  solution_steps: string[];
  final_answer: string;
  times_reviewed: number;
  times_correct: number;
  last_reviewed_at: string | null;
  note: string;
  /** 这一轮是第几轮。没过从头再来，就多一轮。 */
  cycle: number;
  /** 这一轮的五次：隔几天、哪天做、过了没。 */
  schedule: ReviewSlot[];
  next: {
    id: number;
    sequence: number;
    due_day: string;
    overdue: boolean;
  } | null;
  history: ReviewRecord[];
  /** 从哪来：能点回去的那次练习或那份卷子。 */
  session_id?: number;
  paper_id?: number;
  question_photo_id?: number | null;
}

export interface MistakeBook {
  status: MistakeStatus;
  counts: { open: number; due: number; mastered: number; retired: number };
  upcoming: { due_day: string; count: number }[];
  rows: MistakeEntry[];
}

export interface PlanEntry {
  kind:
    "review" | "practice" | "diagnose" | "help" | "paper" | "explore" | "mix";
  title: string;
  reason: string;
  minutes: number;
  /** 盲测是章内混合还是跨章混合。 */
  scope?: string;
  /** 试卷讲评：讲的是哪份卷子。 */
  paper_id?: number;
  kp_id?: string;
  kp_name?: string;
  tier?: number;
  tier_name?: string;
  count?: number;
  kp_ids?: string[];
  /** 做完没有。排出来的时候没有这两项，存下来才有。 */
  done?: boolean;
  /** 做这件事用的是哪几次练习。 */
  session_ids?: number[];
  /** 不是排出来的，是孩子自己做的。 */
  unplanned?: boolean;
  /** 错题复习：做完这一次还剩几道到期。 */
  left?: number;
  /** 这一件事是哪一科的。跨学科的计划（今日、周计划）里才有。 */
  subject?: string;
  subject_name?: string;
}

/** 今天的计划。由代码按记录排：到期复习、周计划里定的、报告点名的重点、正在学的、练得少的。
 * 存在库里，做完的会打勾。 */
export interface TodayPlan {
  day: string;
  status: "active" | "done" | "expired";
  status_word: string;
  /** 今天排了多少分钟、几件事，做完了几件。 */
  minutes: number;
  estimated: number;
  done: number;
  total: number;
  due_reviews: number;
  entries: PlanEntry[];
  note: string;
  /** 刚过完的那个月，教练写了信（月报）：页面最上面给个入口。过了些日子就不再提。 */
  letter?: { id: number; period_start: string; period_end: string } | null;
  /** 家长还没说过学校讲到哪了：界面给出“去标一下”的入口。 */
  needs_progress: boolean;
  /** 还没标“讲到哪了”的是哪几科。 */
  progress_missing: string[];
  /** 今天已经练了多少秒、一天按多少秒排计划。 */
  used_today: number;
  limit_today: number;
}

/* ---------- 周计划 ---------- */

export type WeekStatus = "draft" | "confirmed" | "closed";

export interface WeekSession {
  day: string;
  kind: "review" | "practice" | "diagnose" | "mix";
  kind_word: string;
  kp_id: string;
  kp_ids: string[];
  kp_name: string;
  minutes: number;
  count?: number;
  title: string;
  reason: string;
  /** 这一科是哪一科的。周计划是各科一起排的。 */
  subject?: string;
  subject_name?: string;
}

export interface WeekDay {
  day: string;
  label: string;
  today: boolean;
  past: boolean;
  sessions: WeekSession[];
  minutes: number;
  /** 一天按多少分钟排计划。 */
  limit: number;
  /** 一天最多排几项学习（寒暑假两项）。 */
  slots?: number;
}

export interface WeekTalkEntry {
  who: "student" | "coach" | "parent";
  text?: string;
  /** 教练或家长这一轮改成了什么。 */
  notes?: string[];
  /** 想改没改成的，和为什么。 */
  refused?: string[];
  /** 教练这一轮没接上话。 */
  fallback?: boolean;
}

export interface WeekChange {
  op: "move" | "skip" | "add";
  day?: string;
  kind?: "practice" | "review" | "diagnose" | "mix";
  kp_id?: string;
  to?: string;
  /** 复习、诊断是哪一科的。 */
  subject?: string;
}

export interface WeekPlan {
  id: number;
  week_start: string;
  week_end: string;
  status: WeekStatus;
  status_word: string;
  goal: string;
  focus: { kp_id: string; kp_name: string }[];
  minutes: number;
  days: WeekDay[];
  talk: WeekTalkEntry[];
  parent_note: string;
  note: string;
  /** 家长想加一项时能挑的知识点。 */
  topics: {
    kp_id: string;
    kp_name: string;
    reason: string;
    subject?: string;
    subject_name?: string;
  }[];
  can_talk: boolean;
  can_adjust: boolean;
  can_confirm: boolean;
  /** 这一周是谁定的；初中起学生自己也能定（can_confirm_self）。 */
  confirmed_by?: "parent" | "student" | "";
  can_confirm_self?: boolean;
  /** 寒暑假：一天排两项。 */
  vacation?: string;
  report: { id: number; title: string } | null;
}

/* ---------- 成长路线图 ---------- */

export type RoadStatus =
  "untaught" | "gap" | "solid" | "working" | "weak" | "unknown";

export interface RoadPoint {
  id: string;
  name: string;
  level: string;
  tier_cap: number | null;
  status: RoadStatus;
  status_word: string;
  tier: number | null;
  attempts: number;
  correct: number;
  /** 错题本里在复习的有几道。 */
  mistakes: number;
}

export interface RoadChapter {
  key: string;
  /** 章的完整叫法，照这个显示：“第 3 章 …”，英语、语文是“六年级上册 第 1 单元 …”。 */
  label: string;
  /** 哪一册。章名里没写的是空串。 */
  volume: string;
  number: number;
  name: string;
  state: "" | "taught" | "current";
  state_word: string;
  points: RoadPoint[];
}

export interface Roadmap {
  subject: string;
  grade: number;
  grade_label: string;
  progress_set: boolean;
  words: Record<RoadStatus, string>;
  counts: Partial<Record<RoadStatus, number>>;
  chapters: RoadChapter[];
  earlier_grades: {
    grade: number;
    grade_label: string;
    kps: number;
    practised: number;
    solid: number;
  }[];
}

export interface Turn {
  seq: number;
  speaker: Speaker;
  kind: TurnKind;
  text: string;
  meta: Record<string, unknown> | null;
  /** 这句话是在哪道题上说的。开讲、收尾这些不在某道题上的话是 null。 */
  item_id: number | null;
}

export interface ConfirmationPayload {
  item_id?: number;
  artifact_id?: number;
  stem?: string;
  figure_note?: string;
  kp_ids?: string[];
  tier?: number;
  lines?: string[];
  reason?: string;
}

export interface Confirmation {
  id: number;
  kind: string;
  payload: ConfirmationPayload;
  created_at: string;
}

export interface RunStep {
  name: string;
  status: string;
}

export interface RunView {
  id: number;
  kind: string;
  status: string;
  error: string;
  steps: RunStep[];
}

/** 此刻哪个角色正在为这次练习调模型（给界面显示进度用）。count 是它同时做几份。
 *  task 是它在做的那件事的编号：验题员既验题（verifier）也解题（solver），靠它分清。 */
export interface AtWork {
  role: string;
  task: string;
  count: number;
}

/** 此刻某个角色正在想的：模型边想边吐出来的那段话。只带最后一段（后端留了上限），
 *  seconds 是已经想了多久，chars 是一共想了多少字。点开才看：里面可能就有答案。 */
export interface Thought {
  role: string;
  task: string;
  seconds: number;
  chars: number;
  text: string;
}

export interface SessionView {
  session: SessionHead;
  student: SessionStudent;
  item: Item | null;
  turns: Turn[];
  confirmation: Confirmation | null;
  busy: boolean;
  runs: RunView[];
  at_work: AtWork[];
  thinking?: Thought[];
}

export interface Action {
  action:
    | "say"
    | "hint"
    | "view_solution"
    | "submit"
    | "draft"
    | "confirm"
    | "next_question"
    | "reopen_reading"
    | "add_own_question"
    | "variant";
  text?: string;
  level?: number;
  artifact_id?: number;
  confirmation_id?: number;
  status?: "accepted" | "rejected";
  lines?: string[];
  stem?: string;
  figure_note?: string;
  direction?: "easier" | "harder";
}

export interface ResolveInput {
  status: "accepted" | "rejected";
  lines?: string[];
  stem?: string;
  figure_note?: string;
}

// ---------- 试卷和报告 ----------

/** 一道题在卷面上的对错。none 是没能判断。 */
export type Mark = "correct" | "wrong" | "partial" | "blank" | "none";

export type PaperStatus = "importing" | "confirming" | "ready" | "failed";

/** 一道题在一页上的位置：[第几页, [x0, y0, x1, y1]]，都是相对页宽页高的千分比。 */
export type PlacedBox = [number, number[]];

/** 等家长核对时的一道题：录入员读出了什么，系统建议了什么。 */
export interface DraftItem {
  key: string;
  page: number;
  boxes: PlacedBox[];
  number: string;
  stem: string;
  options: string[];
  kind: "choice" | "fill" | "solve";
  figure_note: string;
  student_answer: string;
  teacher_mark: string;
  score_full: number | null;
  score_got: number | null;
  unclear: string[];
  prepared?: boolean;
  located?: boolean;
  prepare_failed?: string;
  kp_ids: string[];
  kp_names: string[];
  tier: number;
  tier_name: string;
  question_type?: string;
  solution_steps: string[];
  final_answer: string;
  key_idea: string;
  verification?: Record<string, unknown>;
  solution_missing?: string;
  /** 老师判对、录卷时先没解的题：参考解答要用的时候再解。 */
  solution_deferred?: boolean;
  mark: Mark;
  mark_source: "teacher" | "code" | "system" | "none";
  mark_word: string;
  must_check: boolean;
  mark_note?: string;
  grading?: {
    final_correct: boolean;
    comment?: string;
    steps?: {
      index: number;
      student_text: string;
      is_correct: boolean;
      issue: string;
    }[];
    /** 答案不唯一的题（作文、阅读、简答）按采分点批的结果。 */
    rubric?: Rubric | null;
  } | null;
  error_type?: string;
  error_name?: string;
  first_error_step?: number | null;
}

/** 家长在确认卡上手上的那道题：读数加上"核对过没有"。 */
export type EditableItem = DraftItem & { mark_checked?: boolean };

/** 入库之后卷子上的一道题。 */
export interface PaperItemView {
  id: number;
  position: number;
  number: string;
  page: number;
  box: number[];
  stem: string;
  options: string[];
  kind: "choice" | "fill" | "solve";
  figure_note: string;
  student_answer: string;
  mark: Mark;
  mark_word: string;
  score_full: number | null;
  score_got: number | null;
  teacher_comment: string;
  kp_ids: string[];
  kp_names: string[];
  tier: number;
  tier_name: string;
  solution_steps: string[];
  final_answer: string;
  key_idea: string;
  crop_url: string;
  question_id: number | null;
  reviewed: boolean;
  error_type: string;
  error_name: string;
  first_error_step: number | null;
  graded_correct: boolean | null;
  /** 按采分点批过的主观题：采分点、每一稿、先改哪一处。 */
  rubric?: Rubric | null;
}

/** 录入一份卷子的进度：走到哪一步、几页里读完了几页。讲评的进度是另一个 PaperProgress。 */
export interface IntakeProgress {
  stage: string;
  done: number;
  total: number;
}

export interface PaperView {
  paper: {
    id: number;
    student_id: number;
    subject: string;
    title: string;
    grade: number;
    exam_date: string;
    total_score: number | null;
    score: number | null;
    status: PaperStatus;
    note: string;
    /** 自己出的练习卷回填进来的：来源是哪张卷子、做了多久。 */
    worksheet_id?: number | null;
    minutes_taken?: number | null;
    created_at: string;
    confirmed_at: string | null;
  };
  student: {
    id: number;
    name: string;
    nickname: string;
    grade_label: string;
    coach_name: string;
    share_questions: boolean;
    onboarding_state: string;
  };
  pages: { id: number; url: string; number: number }[];
  busy: boolean;
  stage: string;
  stage_word: string;
  progress: IntakeProgress | null;
  draft: { items: DraftItem[]; notes: string[] } | null;
  items: PaperItemView[];
  confirmation: { id: number } | null;
  report: { id: number; kind: string; title: string } | null;
  error: string;
  can_reread: boolean;
  can_resume: boolean;
  runs: RunView[];
}

export interface PaperSummary {
  id: number;
  student_id: number;
  title: string;
  /** 哪一科的卷子。 */
  subject: string;
  status: PaperStatus;
  note: string;
  exam_date: string;
  total_score: number | null;
  score: number | null;
  pages: number;
  first_page_url: string;
  items: number;
  counts: Record<Mark, number>;
  report_id: number | null;
  report_kind: string;
  /** 录到一半断了（关了应用、出了错），还没入库：要人回来点“接着录入”。 */
  stalled: boolean;
  /** 入了库，报告没写完：要人回来点“接着写报告”。 */
  report_pending: boolean;
  created_at: string;
  confirmed_at: string | null;
}

// 试卷汇总。三个口径各算各的：卷面得分是家长填的总分；按分值是卷面上写了分值的题
// 加起来算；按题数是每道题做对算 1、部分对算半。两份卷子都有分值就按分值比，不然按题数比。
export type ExamBasis = "points" | "items";

export interface ExamPoints {
  /** 写了分值的题有几道、满分加起来多少、得了多少。 */
  items: number;
  full: number;
  got: number;
  rate: number;
}

export interface ExamCounts {
  items: number;
  correct: number;
  partial: number;
  wrong: number;
  blank: number;
  /** 按题数的得分率。一道判过的题都没有就是 null。 */
  rate: number | null;
}

/** 卷面上的一道原题：点得回去看。 */
export interface ExamProof {
  id: number;
  label: string;
  mark: Mark;
  paper_id: number;
  url: string;
  path: string;
}

/** 一份卷子在汇总里的样子。 */
export interface ExamCard {
  paper_id: number;
  title: string;
  subject: string;
  /** 算哪一天考的：填了考试日期就是那天，没填按入库那天。 */
  day: string;
  exam_date: string;
  items: number;
  counts: Record<Mark, number>;
  rate: number | null;
  /** 题上没写分值就是 null。 */
  points: ExamPoints | null;
  score: number | null;
  total_score: number | null;
  report_id: number | null;
  /** 稳到第几档：站稳了的最高一档（两三道几乎都对，或者四道往上做对一半以上）。
   * 哪一档都说不准就是 0。 */
  solid_tier: number;
  weak: { kp_id: string; name: string; status: string }[];
  /** 汇总里才有：和上一张是按哪个口径比的、涨了多少个百分点（第一份卷子是 null）。 */
  basis?: ExamBasis;
  change?: number | null;
}

export interface ExamShape {
  tiers: (ExamCounts & {
    tier: number;
    name: string;
    /** 这一档只考了一道，说明不了什么。 */
    few: boolean;
    steady: boolean;
    /** 稳、不稳，还是说不准（题太少，或者对得不多不少）。 */
    word: string;
  })[];
  solid_tier: number;
  /** 弱的章排在前面。没挂知识点的题算在“没挂知识点”里。 */
  chapters: (ExamCounts & { chapter: string })[];
  kinds: (ExamCounts & { kind: string; name: string })[];
  points: ExamPoints | null;
}

export type ExamGroup =
  | "improved"
  | "regressed"
  | "still_weak"
  | "not_tested"
  | "new_weak"
  | "unjudged"
  | "solid";

export interface ExamGroupEntry {
  kp_id: string;
  name: string;
  /** 上一次、这一次诊断员说的：稳、不稳、不会。那一次没考到就是 null。 */
  before: string | null;
  now: string | null;
  before_word: string;
  now_word: string;
  before_items: ExamProof[];
  now_items: ExamProof[];
  /** 两次考试之间，练习里做了几道、独立做对几道。 */
  practised: { items: number; clean: number };
}

export interface ExamCompare {
  previous: ExamCard;
  now: ExamCard;
  basis: ExamBasis;
  before_rate: number | null;
  now_rate: number | null;
  /** 按百分点说的涨落。 */
  change: number | null;
  days: number;
  groups: Record<ExamGroup, ExamGroupEntry[]>;
  /** 两次都考到的章，退得最多的排在前面。 */
  chapters: { chapter: string; before: number | null; now: number | null }[];
  practice: Record<string, { items: number; clean: number }>;
}

/** 到现在还不稳、不会的知识点。 */
export interface ExamWeak {
  kp_id: string;
  name: string;
  status: string;
  status_word: string;
  /** 最后一次考到它的那份卷子。 */
  paper_id: number;
  paper_title: string;
  day: string;
  items: ExamProof[];
  /** 那以后在练习里做了几道、独立做对几道。 */
  practised: { items: number; clean: number };
  /** 考完以后练稳了：不用再催。 */
  settled: boolean;
}

export interface ExamSubject {
  subject: string;
  papers: number;
  latest: ExamCard;
  previous: ExamCard | null;
  solid_tier: number;
  weak: ExamWeak[];
  /** 每一章最近一次考得怎么样，弱的在前。 */
  chapters: (ExamCounts & {
    chapter: string;
    paper_id: number;
    paper_title: string;
    day: string;
  })[];
  /** 最近一份卷子和上一份的对比。只录了一份就是 null。 */
  compare: ExamCompare | null;
  trend_basis: ExamBasis;
  trend: { paper_id: number; day: string; value: number | null }[];
}

export interface PapersOverview {
  subjects: ExamSubject[];
  /** 每一份卷子，新的在前。 */
  history: ExamCard[];
  /** 要家长动手的卷子：等着核对的、录到一半断了的、报告没写完的。 */
  attention: {
    paper_id: number;
    title: string;
    subject: string;
    what: "confirming" | "stalled" | "report_pending";
    word: string;
  }[];
}

/** 家长核对后交回去的确认卡：每一道题原样带回，改过的字段是新的。 */
export interface PaperResolveInput {
  status: "accepted" | "rejected";
  items?: EditableItem[];
  title?: string;
  exam_date?: string;
  total_score?: number | null;
  score?: number | null;
}

/** 一页上每一栏里行与行之间的空白（千分比）。拖题目框时照它吸附。 */
export interface PageColumn {
  x0: number;
  x1: number;
  gaps: number[];
}

export interface PageGuides {
  page: number;
  columns: PageColumn[];
}

export type ReportKind =
  "baseline" | "exam" | "weekly" | "monthly" | "gap" | "bridge";

export interface ReportEvidence {
  kind: string;
  id: number;
  label: string;
  paper_id?: number;
  url?: string;
  /** 点回去的页面：卷子上的原题，或者那一次练习。 */
  path?: string;
}

export interface ReportConclusion {
  text: string;
  kp_id?: string;
  kp_name: string;
  status?: string;
  status_word: string;
  focus?: boolean;
  /** 起点报告里：这个知识点从第几档练起。考后复盘没有。 */
  start_tier?: number | null;
  evidence: ReportEvidence[];
}

/** 学校讲到哪了：本年级的一章。 */
export interface ProgressChapter {
  key: string;
  /** 章的完整叫法，照这个显示。 */
  label: string;
  volume: string;
  number: number;
  name: string;
  /** 空：还没讲；taught：学过了；current：正在学。 */
  state: "" | "taught" | "current";
  state_word: string;
  kp_count: number;
}

export interface ProgressView {
  subject: string;
  grade: number;
  /** 家长说没说过。 */
  set: boolean;
  note: string;
  upto_kp_id: string;
  upto_name: string;
  chapters: ProgressChapter[];
  grade_kps: number;
  grade_taught_kps: number;
  taught_kps: number;
}

export type OnboardingKey = "profile" | "progress" | "paper" | "report";

export interface OnboardingStep {
  key: OnboardingKey;
  title: string;
  done: boolean;
  current: boolean;
}

/** 有作答记录的知识点：现在练第几档。 */
export interface AbilityRow {
  kp_id: string;
  kp_name: string;
  subject: string;
  subject_name: string;
  tier: number;
  tier_name: string;
  rating: number;
  attempts: number;
  correct: number;
}

export interface OnboardingView {
  student_id: number;
  state: string;
  /** 这一页说的是哪一科。 */
  subject: string;
  subject_name: string;
  steps: OnboardingStep[];
  /** 这个孩子学的每一科，初始化各自做到哪了。 */
  subjects: {
    id: string;
    name: string;
    progress: boolean;
    paper: boolean;
    report: boolean;
  }[];
  progress: ProgressView;
  paper: { id: number; title: string; status: string } | null;
  answered: boolean;
  report: { id: number; title: string } | null;
  /** 从记录里算出来的进度和能力。录过做过的卷子、出过起点报告才有。 */
  inference: {
    grade_kps: number;
    grade_taught_kps: number;
    taught_kps: number;
    current: string[];
    ability: AbilityRow[];
    top_tier: number;
    focus: string[];
  } | null;
}

export interface ReportView {
  id: number;
  student_id: number;
  subject: string;
  kind: ReportKind;
  kind_word: string;
  title: string;
  period_start: string;
  period_end: string;
  numbers: Record<string, unknown>;
  conclusions: ReportConclusion[];
  narrative: string;
  source_id: number | null;
  created_at: string;
  /** 起点报告、考后复盘打开来看的时候带着：这张卷子按档、按章、按题型考得怎么样，
   * 和同一科上一张比怎么样。列表里和别的报告是 null。 */
  exam: {
    shape: ExamShape;
    compare: ExamCompare | null;
    /** 失分结构账：丢的分落在底盘、中档还是上限，哪种错因，几分是书写规范丢的。 */
    ledger: LossLedger | null;
  } | null;
}

/** 一份卷子的失分结构账。 */
export interface LossLedger {
  lost: number;
  by_points: boolean;
  tiers: {
    code: string;
    name: string;
    note: string;
    lost: number;
    share: number;
  }[];
  errors: { error_type: string; name: string; lost: number }[];
  standard_lost: number;
  advice: string;
  minutes: number | null;
}

/** 按采分点批一道主观题（作文、阅读、简答）的结果；drafts 是每一稿。 */
export interface Rubric {
  score_full: number;
  /** 分是谁给的：老师给过的（拍来的卷子），升格也不动卷面上的分；没给过的，分由采分点来。 */
  score_source?: "teacher" | "rubric";
  /** 卷面上没印满分：满分是按 10 分假设的，只用来定对错。 */
  full_assumed?: boolean;
  /** 每条采分点值几分（value，各条加起来是满分）、拿到没有；总分是拿到的那几条加出来的。 */
  points: { point: string; got: boolean; note: string; value?: number }[];
  score_got: number;
  advice: string;
  best?: number;
  drafts: {
    text: string;
    points: { point: string; got: boolean; note: string; value?: number }[];
    score_got: number;
    advice: string;
  }[];
}

export interface KpPoint {
  id: string;
  name: string;
  level: string;
  tier_cap: number | null;
  edited: boolean;
}

export interface KpChapter {
  /** 章的完整叫法，照这个显示。 */
  label: string;
  name: string;
  number: number;
  strand: string;
  points: KpPoint[];
}

export interface KpGrade {
  grade: number;
  name: string;
  chapters: KpChapter[];
}

export interface KpDetail extends KpPoint {
  grade: number;
  grade_label: string;
  chapter: string;
  strand: string;
  description: string;
  edited_at: string | null;
  requires: { id: string; name: string }[];
}

export interface KpMeta {
  subject: string;
  /** 课本上怎么称呼一章：“章”或者“单元”。 */
  unit: string;
  region: string;
  textbook: string;
  edition_note: string;
  sources: string[];
  levels: string[];
  orientation: string;
  difficulty_tiers: Tier[];
}

export interface KpEdit {
  name?: string;
  requirement?: string;
  tier_cap?: number;
}

export interface Question {
  id: number;
  stem: string;
  key_idea: string;
  solution_steps: string[];
  final_answer: string;
  difficulty_tier: number;
  kp_ids: string[];
  kp_names: string[];
  grade: number;
  status: string;
  retired_reason: string;
  times_used: number;
  verification: Record<string, unknown>;
  /** 题库里筛选用，比如 期中、2025。 */
  tags: string[];
  /** coach 教练出的；paper 从卷子上录进来的。 */
  source: string;
  origin: string;
  /** 哪一科的题。档位的名字按它说。 */
  subject: string;
  subject_name: string;
  /** 这道题是为哪个孩子录的、出的。空的是公共的。 */
  owner: { id: number; name: string } | null;
  /** 除了主人，别的孩子能不能练到。 */
  shared: boolean;
  created_at: string;
}

export interface QuestionPage {
  rows: Question[];
  total: number;
}

export interface BankOverview {
  /** 没有主人的题，谁都能用。 */
  public: number;
  /** 有主人，主人开着“题目贡献到公共库”。 */
  shared: number;
  /** 有主人，主人关着开关：只在他自己的题库里。 */
  private: number;
  sources: Record<string, number>;
  owners: {
    id: number;
    name: string;
    share_questions: boolean;
    shared: number;
    private: number;
  }[];
  tags: { tag: string; count: number }[];
}

export interface ParentChild {
  id: number;
  name: string;
  nickname: string;
  grade: number;
  grade_label: string;
  coach_name: string;
  avatar: string;
  theme_color: string;
  onboarding_state: string;
  /** 练哪几科，照名字说。 */
  subjects: string[];
  /** 要不要提醒家长升年级：升到几年级、现在是不是提醒的时候。 */
  promotion: { to_grade: number | null; due: boolean };
  /** 初始化还差什么；都做完了是 null。next_subject 是下一步是哪一科的。 */
  setup: { done: number; next: string; next_subject: string } | null;
  /** 等着家长的事：卷子核对、确认卡、这一周的计划。卷子带着是哪一科的。 */
  todo: {
    kind: string;
    id: number;
    text: string;
    to: string;
    subject_name?: string;
  }[];
  today: {
    planned: boolean;
    done: number;
    total: number;
    status_word: string;
    used: number;
    left: number;
    limit: number;
  };
  week: {
    minutes: number;
    sessions: number;
    days: number;
    planned: number;
    done: number;
  } | null;
  week_plan: { id: number; status: string; status_word: string } | null;
  week_report: {
    id: number;
    title: string;
    period_start: string;
    period_end: string;
  } | null;
  mistakes: { open: number; due: number; mastered: number; retired: number };
  /** 入库了、还有题没讲的卷子。 */
  to_review: {
    paper_id: number;
    title: string;
    subject_name?: string;
    left: number;
  }[];
  /** 开着没结束的一次练习。 */
  session: { id: number; mode: string; kind_word: string } | null;
  last_practised: string | null;
  share_questions: boolean;
  questions: { shared: number; private: number };
}

export interface ParentOverview {
  day: string;
  children: ParentChild[];
}

export interface MemoryItem {
  id: number;
  kind: string;
  text: string;
  kp_ids: string[];
  kp_names: string[];
  /** 这条是哪一科看出来的。空着表示关于他这个人，练哪一科都带着。 */
  subject: string;
  subject_name: string;
  created_at: string;
  /** 同一件事见过几回：模型又写了一遍，或者说它和已经知道的是同一件事，就加一，不另记一条。 */
  evidence_count: number;
  /** 哪一场练习里记下来的；卷子上看出来的、家长写的没有。 */
  source_session_id: number | null;
  /** 短期备注到什么时候为止；长期有效的是空。 */
  expires_at: string | null;
}

/** 收起来的一条：说得出为什么收的，觉得收错了能恢复。 */
export interface HiddenMemory extends MemoryItem {
  hidden_at: string | null;
  /** 收起来的原因，说给家长听的。 */
  hidden_why: string;
  /** 被哪一条长期结论取代了。 */
  superseded_by: number | null;
}

export interface MemoryHabits {
  subject: string;
  subject_name: string;
  /** 这一科上他平时怎么做题：程序按最近做过的练习题算的几行话。 */
  lines: string[];
}

export interface MemoryPage {
  items: MemoryItem[];
  kp_states: KpState[];
  habits: MemoryHabits[];
  /** 收起来的和并进长期结论的。 */
  hidden: HiddenMemory[];
}

export interface KpState {
  kp_id: string;
  kp_name: string;
  /** 这个知识点是哪一科的：档位的名字按它说。 */
  subject: string;
  subject_name: string;
  tier: number;
  attempts: number;
  correct: number;
}

export interface MemoryInput {
  student_id: number;
  kind: "preference" | "fact";
  text: string;
  kp_ids: string[];
  /** 说的是哪一科的事；空着各科都带着。挂了知识点的跟着知识点走。 */
  subject?: string;
  /** 临时的备注（这周考试、最近生病）说个有效期，到了就不再带给教练。 */
  expires?: "长期" | "仅本周" | "30天内";
}

/** 改一条记忆：以下几样不给就是不改。 */
export interface MemoryEditInput {
  text: string;
  subject?: string;
  kind?: "preference" | "fact";
  kp_ids?: string[];
}

export interface FileRef {
  id: number;
  url: string;
  kind: string;
}

/** 按页上传之后的一页：图片就是一页，PDF 每页一页。 */
export interface UploadedPage {
  id: number;
  url: string;
  kind: string;
  page: number;
}

/** 录入员从一页上读出的一道题：题号、题干开头、大概的位置（千分比）。 */
export interface SourceQuestion {
  number: string;
  head: string;
  box: number[];
  continued: boolean;
}

export interface SourceReading {
  questions: SourceQuestion[];
  notes: string[];
  read_failed: boolean;
}

export interface ConfirmationRow {
  id: number;
  student_id: number;
  session_id: number | null;
  kind: string;
  status: string;
  payload: ConfirmationPayload;
  resolution: Record<string, unknown> | null;
  created_at: string;
}

export interface DecisionRow {
  id: number;
  ts: string;
  student_id: number;
  session_id: number | null;
  role: string;
  status: string;
  status_label: string;
  purpose: string;
  proposal: string;
  final: string;
  changes: { rule: string; note: string }[];
  error: string;
  attempts: number;
  latency_ms: number;
}

export interface DecisionPage {
  rows: DecisionRow[];
  total: number;
  roles: Record<string, string>;
  statuses: Record<string, string>;
}

/* ---------- 课外探索、拓展库、每周推荐 ---------- */

/** 推荐员挑的一条材料。链接只能出自家长的白名单，编号、链接都是代码从库里抄的。 */
export interface ExplorePick {
  id: number;
  title: string;
  url: string;
  reason: string;
  kp_ids: string[];
  /** 家长登记的授权说明，比如“CC BY-NC”“自己写的”。空的是没登记。 */
  license_tag: string;
  opened: boolean;
}

/** 一次探索里看到的：他问了什么、挂了哪些知识点、可以看的材料。别的练习是 null。 */
export interface ExploreInfo {
  /** 话题的编号：点开一条材料时带着它。 */
  id: number;
  question: string;
  kp_ids: string[];
  kp_names: string[];
  /** 开聊的时候今天的计划还没做完。 */
  plan_pending: boolean;
  /** 聊完以后记下的一句话。没聊完是空的。 */
  summary: string;
  picks: ExplorePick[];
}

/** 探索地图里的一条：这个孩子探索过的一个问题。 */
export interface ExploreTopic {
  id: number;
  session_id: number;
  /** 在哪一科的知识地图下探索的。 */
  subject: string;
  question: string;
  kp_ids: string[];
  kp_names: string[];
  summary: string;
  seconds: number;
  plan_pending: boolean;
  created_at: string;
}

/** 家长白名单里的一个站点：这个域名下的页面可以登记、可以给孩子看。 */
export interface ExtensionSite {
  id: number;
  host: string;
  name: string;
  note: string;
  allowed_at: string;
}

export interface ExtensionItem {
  id: number;
  title: string;
  url: string;
  host: string;
  /** article 文章、video 视频、simulation 小仿真。 */
  kind: string;
  kind_word: string;
  /** 哪一科的材料。 */
  subject: string;
  subject_name: string;
  license_tag: string;
  kp_ids: string[];
  kp_names: string[];
  summary: string;
  /** candidate 等家长抽检、approved 抽检过、retired 下架。 */
  status: string;
  status_word: string;
  source: string;
  note: string;
  checked_at: string | null;
  times_opened: number;
  created_at: string;
  /** 链接的站点还在不在白名单里。不在的不能推荐。 */
  allowed: boolean;
  /** 库里存下的正文有多少字。0 是还没抓、也没贴。 */
  text_length: number;
}

export interface ExtensionItemInput {
  title: string;
  url: string;
  kind?: string;
  /** 哪一科的材料。不写就照挂的知识点定。 */
  subject?: string;
  license_tag?: string;
  kp_ids?: string[];
  summary?: string;
  /** 站点不让程序抓的，把正文贴进来。 */
  text?: string;
}

/** 这一周的课外推荐。一周只挑一次。 */
export interface WeeklyRecommendation {
  id: number;
  week_start: string;
  /** pending 还没看、opened 点开过、dismissed 不感兴趣。 */
  status: string;
  status_word: string;
  /** 推荐员的话；库里挑不出来时是“暂时没有对得上的材料”。 */
  feedback: string;
  items: ExplorePick[];
}

export interface Recommendations {
  week_start: string;
  /** 还在挑的那一会儿是空的：稍后再来读一次。 */
  current: WeeklyRecommendation | null;
  /** 库里没有能给他挑的（没有抽检过的材料，或者和他学过的、感兴趣的都对不上）。 */
  empty_library: boolean;
}

export interface AskSection {
  id: string;
  title: string;
}

/** 使用指导里和这一问相关的一段原文。 */
export interface AskPassage {
  id: string;
  title: string;
  /** 小标题；常见问题是它的问题；整节一段的没有。 */
  heading: string;
  /** 开头的【】里是这一项的小标题。 */
  text: string;
}

export interface AskAnswer {
  thread_id: string;
  reply: string;
  /** 没用上模型（没接，或者没回上来）：给的是使用指导里的段落，不是话。 */
  fallback: boolean;
  /** 回答被程序改过的地方，说给家长听的。 */
  notes: string[];
  sections: AskSection[];
  passages: AskPassage[];
}

/** 一个薄弱点：成长路线、卷子的诊断结论、错题本里来的，带着为什么。 */
export interface WeakPoint {
  kp_id: string;
  name: string;
  chapter: string;
  status: string;
  status_word: string;
  mistakes: number;
  attempts: number;
  correct: number;
  /** 练过的才有；以前年级的只因为错题列进来的没有。 */
  tier: number | null;
  reason: string;
}

export interface WorksheetQuestion {
  id: number;
  stem: string;
  solution_steps: string[];
  final_answer: string;
  key_idea: string;
}

/** 一种题型：照上海中考、高考卷面上有的题型定的。 */
export interface QTypeOption {
  code: string;
  name: string;
  /** 给家长看的一句话。 */
  note: string;
  /** 单题围着知识点出；不是单题的是成套的（阅读、完形、作文），不绑某一个知识点。 */
  single: boolean;
  /** 勾上它默认出几道；最多能出几道。 */
  count: number;
  most: number;
}

export interface QTypesView {
  /** 中考还是高考的题型：预备班到初三照中考，高一以上照高考。 */
  stage: string;
  types: QTypeOption[];
}

export interface WorksheetItem {
  at: number;
  /** 单题考的知识点；成套的题型（阅读、作文）不绑知识点，是空的。 */
  kp_id: string;
  kp_name: string;
  /** 组合题串的是哪几个知识点；别的题是空的。 */
  combo: string[];
  /** 成套的题型这一篇优先围绕的知识点。 */
  focus: string;
  tier: number;
  tier_word: string;
  /** 照哪种题型出的；没勾题型的卷子是空的。 */
  qtype: string;
  qtype_name: string;
  /** 答案不唯一的题（作文、阅读、简答）：回填时把作答打进来，按采分点批。 */
  subjective?: boolean;
  /** 纸上留多大的作答地方：blank 一大块；short 两三行；lines 几行横线；essay 一篇作文的地方；none 不留。 */
  work: "blank" | "short" | "lines" | "grid" | "essay" | "none";
  lines: number;
  /** pending 还没出；ok 出好了；failed 几回都没对上，这一题空着 */
  status: "pending" | "ok" | "failed";
  note: string;
  question: WorksheetQuestion | null;
  /** 模拟考试的卷子：这道题几分。练习卷没有这一项。 */
  score?: number | null;
}

export interface WorksheetView {
  id: number;
  student_id: number;
  subject: string;
  subject_name: string;
  title: string;
  /** 做完回填过的：录成的那份卷子。回填过就不再给回填的表。 */
  paper_id?: number | null;
  /** drafting 还在出；ready 出好了；interrupted 出到一半停了，可以接着出 */
  status: "drafting" | "ready" | "interrupted";
  /** now 现在练到第几档就出第几档；up 比现在高一档；"3" 到 "6" 是固定出第几档 */
  tier_mode: string;
  created_at: string;
  finished_at: string | null;
  total: number;
  done: number;
  ok: number;
  failed: number;
  kps: { kp_id: string; name: string; tier: number }[];
  /** 卷子上按题型分成几块，照卷面上的先后；每块是第几题到第几题。 */
  types: { code: string; name: string; numbers: number[] }[];
  items: WorksheetItem[];
}

export interface WorksheetInput {
  student_id: number;
  subject: string;
  /** 一个都不挑也行：只勾成套的题型时不用挑知识点。 */
  kp_ids: string[];
  per_kp: number;
  tier_mode: string;
  /** 勾上的题型和各出几道：{ reading: 2 }。一个都不给就照老样子出解答题。 */
  qtypes: Record<string, number>;
  /** 组合题几个知识点一组（0 是不出），出几道。 */
  combo_size: number;
  combo_count: number;
}

/** 卷面上的一大题里的一个小标题下是卷面上第几道题（“默写与运用”下面是第 1 题）。 */
export interface MockPart {
  at: number;
  /** 小标题（“默写与运用”“Section A”）；单题没有。 */
  label: string;
}

/** 卷面上的一大题：名字和里面的题在卷面上是第几道。 */
export interface MockSection {
  name: string;
  parts: MockPart[];
}

/** 一场模拟考试自己的事：照哪种卷子出的、限时多久、卷子出好没有。 */
export interface MockInfo {
  id: number;
  subject: string;
  /** 照哪种卷子出的：中考还是高考。 */
  style: string;
  /** 限时几分钟（印在卷首）。 */
  minutes: number;
  total_score: number;
  /** 拔高：每一道都高一档。 */
  stretch: boolean;
  /** 卷首的一句话：纸面上做不了的部分说清楚（听力由家长读、听说测试另行上机考）。 */
  note: string;
  /** 这份卷面照什么定的（对着哪一年的真题核的、哪些是推定的）。 */
  basis: string;
  /** 分几大题。开完以后卷面结构改过版的，这里是空的，页面按题型分块。 */
  sections: MockSection[];
  /** 卷子出好没有：drafting 还在出；ready 出好了；interrupted 出到一半停了。 */
  status: string;
  /** 押题卷：每一道考什么是按真题的排法定的，题目照旧是新出的。 */
  predict: boolean;
  /** 押题卷上每一道的依据，和卷面上的题一一对应（第几道就是第几条）。 */
  reasons: string[];
  /** 押题照的是题库里哪几份真题。 */
  papers: { year: number; season: string; title: string; kind: string }[];
}

/** 一场模拟考试的卷子：和练习卷一个样子，每道题多一个分值。 */
export interface MockView extends WorksheetView {
  mock: MockInfo;
}

/** 模拟考试的列表里一行。 */
export interface MockRow extends MockInfo {
  title: string;
  created_at: string;
  total: number;
  /** 出好了几道；failed 是几回都没对上、卷子上空着的。 */
  ready: number;
  failed: number;
}

export interface MockChapter {
  key: string;
  name: string;
  /** 这一章一共几个知识点。 */
  kps: number;
  /** 其中孩子学过的几个（家长没说过讲到哪就是全部）。 */
  taught: number;
  /** 毕业班的模拟卷照整个学段出：这一章是几年级的。 */
  grade?: string;
}

/** 开一场模拟考试之前给家长看的：卷子长什么样、能考哪些章、大概多久多少钱。 */
export interface MockForm {
  /** 这一科能不能开模拟考。不能的话看 reason。 */
  available: boolean;
  subject: string;
  reason?: string;
  stage?: string;
  style?: string;
  minutes?: number;
  questions?: number;
  total_score?: number;
  /** 卷面分几大题，每大题几道、每题几分（成套的题一篇算一道）。 */
  sections?: { name: string; count: number; scores: number[] }[];
  /** 卷首的一句话（纸面上做不了的部分说清楚）；没有就不带。 */
  note?: string;
  /** 这份卷面照什么定的。 */
  basis?: string;
  chapters: MockChapter[];
  /** 家长说过学校讲到哪了没有。 */
  known: boolean;
  minutes_est?: number;
  cost_est?: number;
  /** 这一科能不能出押题卷（题库里有真题，或者整理过历年卷面的排法）。 */
  predict?: boolean;
  /** 押题是照什么押的，一句实话。 */
  predict_basis?: string;
  /** 这一科的内容在知识地图里记到低年级为止时，说一声照哪个年级的出；别的时候是空。 */
  scope?: string;
  /** 照哪几个年级的章出：平时一个（本年级），毕业班是整个学段。 */
  scope_grades?: number[];
}

/** 题库里的一道真题。 */
export interface ExamQuestion {
  /** 卷面上第几道（从 1 数，各大题接着数）。 */
  at: number;
  /** 卷面上的题号。 */
  number: number;
  /** 题型（对着题型目录的代码）；认不出的空着。 */
  qtype: string;
  /** 这一题几分；回忆版上看不到的是 0。 */
  score: number;
  /** 考点：知识地图里的知识点名字，或者名字里的一截；没标的空着。 */
  kps: string[];
  /** 原题有图（图没有收进来）。 */
  figure: boolean;
  /** 这一道前面连着的材料（阅读的正文、实验的流程）。 */
  lead: string;
  stem: string;
  answer: string;
  solution: string;
}

export interface ExamSection {
  name: string;
  /** 大题后面那一括号（本大题共 6 小题…）。 */
  note: string;
  /** 这一大题共用的材料。 */
  material: string;
  questions: ExamQuestion[];
}

/** 题库里的一份卷子。上海不公开发卷，卷头说清出处和可信程度。 */
export interface ExamPaper {
  stage: string;
  subject: string;
  year: number;
  /** 高考写春考、秋考；中考留空。 */
  season: string;
  title: string;
  /** 公开转录 / 回忆版。 */
  kind: string;
  source: string;
  /** 给家长看的实话：哪里可能不准。 */
  quality: string;
  minutes: number;
  total: number;
  /** 卷子全不全。 */
  complete: boolean;
  count: number;
  /** 参考答案整段；回忆版常常对不到每一道题。 */
  answer_text: string;
  sections: ExamSection[];
}

export interface ExamCatalogue {
  groups: {
    stage: string;
    subject: string;
    papers: {
      year: number;
      season: string;
      title: string;
      kind: string;
      complete: boolean;
      count: number;
      total: number;
      minutes: number;
      quality: string;
    }[];
  }[];
  /** 家长自己收来的卷子放进这个文件夹。 */
  folder: string;
  /** 读不出来的文件。 */
  problems: string[];
}

/** 家长从网上复制、贴进来的一份卷子：卷头几项，加上卷子的文字。 */
export interface ExamDraft {
  subject: string;
  stage: string;
  year: number;
  /** 春考、秋考；中考留空。 */
  season: string;
  title: string;
  kind: string;
  source: string;
  quality: string;
  complete: boolean;
  text: string;
}

/** 贴进来的卷子切成了什么样（只看，没存）。 */
export interface ExamCut {
  title: string;
  count: number;
  minutes: number;
  total: number;
  /** 几道题没认出分值。 */
  unscored: number;
  /** 没归进任何一道题里的行（卷首的说明之类）。 */
  outside: string[];
  sections: {
    name: string;
    note: string;
    material: string;
    questions: {
      number: number;
      score: number;
      qtype: string;
      figure: boolean;
      lead: string;
      head: string;
    }[];
  }[];
}

/** 一科一个学段的规律：题库里有哪些卷子、考点考过几回、历年卷面每一处常考什么。 */
export interface ExamPatterns {
  subject: string;
  stage: string;
  available: boolean;
  papers: {
    year: number;
    season: string;
    title: string;
    kind: string;
    complete: boolean;
    count: number;
  }[];
  questions: number;
  /** 其中标了考点的题数。 */
  labelled: number;
  /** 考点频次榜：考过几份卷子、一共几道题、在哪。 */
  hot: { tag: string; papers: string[]; count: number; where: string }[];
  /** 历年卷面的排法是照什么整理的。 */
  notes: string;
  rows: {
    section: string;
    first: number;
    last: number;
    topics: string[];
    how: string;
  }[];
}
