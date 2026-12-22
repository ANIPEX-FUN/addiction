// Use an isolated seeded mirror with workers stopped and Redis offline.
import http from "k6/http";
import { check } from "k6";
import exec from "k6/execution";

const base = __ENV.BASE_URL || "http://api:8000/api/v2/";
const ids = [__ENV.STALE_ID, __ENV.EXPIRED_ID];
export const options = {
  scenarios: { outage: { executor: "constant-arrival-rate", rate: Number(__ENV.RPS || 100),
    timeUnit: "1s", duration: __ENV.DURATION || "30s", preAllocatedVUs: 50, maxVUs: 100 } },
  thresholds: {
    checks: ["rate==1"], dropped_iterations: ["count==0"],
    "http_req_duration{state:stale}": ["p(99)<400"],
    "http_req_duration{state:expired}": ["p(99)<400"],
  },
  summaryTrendStats: ["avg", "p(95)", "p(99)", "max"],
};

export default function () {
  const i = exec.scenario.iterationInTest % 2;
  const response = http.get(base + "anime/" + ids[i], { tags: { state: i ? "expired" : "stale" } });
  check(response, i ? {
    "expired enqueues refresh": r => r.status === 202 &&
      r.headers["Retry-After"] === "2" && /^\/api\/v2\/jobs\/\d+$/.test(r.headers.Location),
  } : {
    "stale stays readable": r => r.status === 200 && r.headers["X-Data-Freshness"] === "stale",
  });
}
