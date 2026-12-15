// 作者: Niles Yang，商用必究
import type { AtWork } from "../../types";

/** 这个角色此刻在做的事，一句话。count 是它同时做几份（同时出了几稿），不说就是一份。
 *  status 是题目卡的状态（preparing、grading）：同一个角色在不同一步做的事不一样。 */
export function atWorkPhrase(
  entry: Pick<AtWork, "role" | "task"> & { count?: number },
  status: string,
): string {
  const { role, task } = entry;
  const count = entry.count ?? 1;
  switch (role) {
    case "出题员":
      return count > 1 ? `出题员在同时出 ${count} 份题` : "出题员在出题";
    case "验题员":
      // 验题员有好几个身份，认事不认岗位（task）：解孩子自己拍来的题、核对画好的图、
      // 核对教练说到的事实，剩下的是给出题员的题把关。
      if (task === "solver") return "解题员在独立解这道题";
      if (task === "figure_check") return "验题员在核对画好的图";
      if (task === "fact_check") return "验题员在核对教练说的对不对";
      return count > 1 ? `验题员在同时验 ${count} 份` : "验题员在独立做这道题";
    case "核对员":
      return "核对员在核对两边的答案";
    case "录入员":
      return status === "grading" ? "录入员在读你写的" : "录入员在读题";
    case "标注员":
      return "标注员在看这是哪个知识点";
    case "批改员":
      return "批改员在逐步看你的作答";
    case "画图员":
      return "画图员在画讲解用的图";
    case "记忆管理员":
      return "记忆管理员在写今天的小结";
    case "教练":
      return "教练在想";
    default:
      return `${role}在工作`;
  }
}
