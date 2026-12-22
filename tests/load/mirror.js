import http from "k6/http";
import exec from "k6/execution";
import { check } from "k6";

const base = __ENV.BASE_URL || "http://api:8000/api/v2/";
const routes = ["search?q=" + (__ENV.QUERY || "Dark"), "anime/" + (__ENV.ANIME_ID || 1), "schedule"];
const thresholds = {
  checks: ["rate>0.999"],
  http_req_failed: ["rate<0.001"],
  dropped_iterations: ["count==0"],
};
for (const route of routes) {
  thresholds["http_req_duration{endpoint:" + route.split(/[/?]/)[0] + "}"] = ["p(99)<" + (__ENV.P99 || 150)];
}
export const options = {
  scenarios: { mirror: { executor: "constant-arrival-rate", rate: Number(__ENV.RPS || 100),
    timeUnit: "1s", duration: __ENV.DURATION || "60s", preAllocatedVUs: Number(__ENV.VUS || 60), maxVUs: 300 } },
  thresholds,
  summaryTrendStats: ["avg", "p(95)", "p(99)", "max"],
};
export function setup() {
  for (const route of routes) {
    for (let i = 0; i < 18; i++) {
      if (http.get(base + route).status !== 200) {
        throw new Error("Seed the mirror before benchmarking " + route);
      }
    }
  }
}
export default function () {
  const route = routes[exec.scenario.iterationInTest % routes.length];
  const response = http.get(base + route, { tags: { endpoint: route.split(/[/?]/)[0] } });
  check(response, { "mirror returned 200": r => r.status === 200 });
}
