import { Suspense } from "react";
import Transactions from "../../../features/transactions";
import { Loading } from "../../../components/ui";

export default function Page() {
  return <Suspense fallback={<Loading />}><Transactions /></Suspense>;
}
