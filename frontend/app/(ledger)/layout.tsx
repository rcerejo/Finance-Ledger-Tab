import type { ReactNode } from "react";
import { Workspace } from "../../components/workspace";

export default function LedgerLayout({ children }: { children: ReactNode }) {
  return <Workspace>{children}</Workspace>;
}
