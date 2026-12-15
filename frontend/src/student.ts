// 作者: Niles Yang，商用必究
import { createContext, useContext } from "react";
import type { Boot, Student } from "./types";

const KEY = "tutor.current_student";
// 每个孩子各记一份现在看的是哪一科：{ "3": "physics" }。
const SUBJECT_KEY = "tutor.current_subject";

/** 一科叫什么。各处都从启动信息里查；周报是各科合在一起的，记的是 all。 */
export function subjectName(
  boot: Boot | null | undefined,
  id: string | undefined | null,
): string {
  if (!id) return "";
  if (id === "all") return "各科";
  return boot?.subjects.find((item) => item.id === id)?.name ?? id;
}

export interface Who {
  students: Student[];
  /** 档案读过一遍了没有。没读过之前 students 是空的，不等于还没有档案。 */
  ready: boolean;
  current: Student | null;
  /** 现在看的是哪一科。按孩子分别记在浏览器里；这个孩子只学一科时就一直是那一科。 */
  subject: string;
  /** 一科叫什么。 */
  subjectName: (id: string | undefined | null) => string;
  /** 切到另一个孩子。记在浏览器里，下次打开还是他。 */
  choose: (id: number) => void;
  /** 切到另一科。记在浏览器里，下次打开还是这一科。 */
  chooseSubject: (id: string) => void;
  refresh: () => Promise<void>;
}

export const StudentContext = createContext<Who | null>(null);

export function remembered(): number | null {
  const raw = window.localStorage.getItem(KEY);
  return raw ? Number(raw) : null;
}

export function remember(id: number): void {
  window.localStorage.setItem(KEY, String(id));
}

function rememberedSubjects(): Record<string, string> {
  try {
    const raw = window.localStorage.getItem(SUBJECT_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object"
      ? (parsed as Record<string, string>)
      : {};
  } catch {
    return {};
  }
}

/** 这个孩子上次看的是哪一科。没记过就是 null。 */
export function rememberedSubject(studentId: number): string | null {
  const found = rememberedSubjects()[String(studentId)];
  return typeof found === "string" ? found : null;
}

export function rememberSubject(studentId: number, subject: string): void {
  window.localStorage.setItem(
    SUBJECT_KEY,
    JSON.stringify({ ...rememberedSubjects(), [String(studentId)]: subject }),
  );
}

/** 现在是哪个孩子在用、看的是哪一科。所有学习页面都从这里取，不各自记一份。 */
export function useStudent(): Who {
  const value = useContext(StudentContext);
  if (!value) throw new Error("useStudent 只能在 StudentProvider 里用");
  return value;
}
