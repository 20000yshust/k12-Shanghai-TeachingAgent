import { useParams } from "react-router-dom";
import SessionView from "./practice/SessionView";
import StartArea from "./practice/StartArea";

export default function PracticePage() {
  const { id } = useParams();
  // 按编号绑定：换到另一次练习，页面里的状态从头来。
  return id ? <SessionView key={id} id={Number(id)} /> : <StartArea />;
}
