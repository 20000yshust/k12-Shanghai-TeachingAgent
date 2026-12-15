// 作者: Niles Yang，商用必究
import type { ReactNode } from "react";

export default function Spinner({ children }: { children: ReactNode }) {
  return (
    <p className="waiting">
      <span className="spinner" aria-hidden />
      {children}
    </p>
  );
}
