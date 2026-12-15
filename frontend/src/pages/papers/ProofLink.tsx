// 作者: Niles Yang，商用必究
import { Link } from "react-router-dom";
import type { ExamProof } from "../../types";

/** 卷面上的一道原题：点得回去看。有截图的带上截图。 */
export default function ProofLink({
  proof,
  title,
}: {
  proof: ExamProof;
  title?: string;
}) {
  return (
    <Link
      className="proof"
      to={proof.path}
      title={title ?? `回到${proof.label}`}
    >
      {proof.url ? <img src={proof.url} alt="" /> : null}
      <span>{proof.label}</span>
    </Link>
  );
}
