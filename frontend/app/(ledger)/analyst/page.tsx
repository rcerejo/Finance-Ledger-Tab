import { Suspense } from "react";
import Analyst from "../../../features/analyst";
import { Loading } from "../../../components/ui";

export default function Page() {
  return <Suspense fallback={<Loading />}><Analyst /></Suspense>;
}
