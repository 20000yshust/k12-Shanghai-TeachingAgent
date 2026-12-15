// 作者: Niles Yang，商用必究
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api } from "../api";
import {
  StudentContext,
  remember,
  remembered,
  rememberedSubject,
  rememberSubject,
  type Who,
} from "../student";
import type { Student } from "../types";

export default function StudentProvider({ children }: { children: ReactNode }) {
  const [students, setStudents] = useState<Student[]>([]);
  // 档案读过一遍了没有。没读过之前 students 是空的，不等于还没有档案。
  const [ready, setReady] = useState(false);
  const [chosen, setChosen] = useState<number | null>(remembered);
  // 每个孩子现在看的是哪一科。
  const [picked, setPicked] = useState<Record<string, string>>(() => ({}));
  // 一科叫什么：从启动信息里取，各页就不用自己再查一遍。
  const [names, setNames] = useState<Record<string, string>>({});

  const refresh = useCallback(async () => {
    setStudents(await api.students.list());
  }, []);

  useEffect(() => {
    api.students
      .list()
      .then(setStudents)
      .catch(() => {
        // 后端没起来的时候，侧栏底下的状态标记会说。
      })
      .finally(() => setReady(true));
    api
      .boot()
      .then((boot) =>
        setNames(
          Object.fromEntries(boot.subjects.map((item) => [item.id, item.name])),
        ),
      )
      .catch(() => {});
  }, []);

  const current =
    students.find((item) => item.id === chosen) ?? students[0] ?? null;
  // 记着的学科这个孩子不学了（档案里改过），就退回他学的第一科。
  const learned = current?.subjects ?? [];
  const wanted = current
    ? (picked[current.id] ?? rememberedSubject(current.id))
    : "";
  const subject = learned.includes(wanted) ? wanted : (learned[0] ?? "math");

  const value = useMemo<Who>(
    () => ({
      students,
      ready,
      // 记着的孩子被归档了，就退回第一个。
      current,
      subject,
      subjectName: (id) =>
        !id ? "" : (names[id] ?? (id === "all" ? "各科" : id)),
      choose(id) {
        setChosen(id);
        remember(id);
      },
      chooseSubject(id) {
        if (current === null) return;
        setPicked((previous) => ({ ...previous, [current.id]: id }));
        rememberSubject(current.id, id);
      },
      refresh,
    }),
    // current、subject 都是从 students、chosen、picked 里算出来的。
    [students, ready, current, names, subject, refresh],
  );

  return <StudentContext value={value}>{children}</StudentContext>;
}
