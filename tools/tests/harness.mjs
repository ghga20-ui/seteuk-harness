// 화면 시험이 함께 쓰는 규칙 자료와 결과 출력.
import { readFileSync } from "node:fs";

export const RULES = JSON.parse(
  readFileSync(new URL("../../wiki/규칙.json", import.meta.url), "utf-8")
);

export function reporter() {
  let pass = 0, fail = 0;
  const ok = (cond, label, extra = "") => {
    if (cond) { pass++; console.log(`PASS  ${label}`); }
    else { fail++; console.log(`★FAIL★  ${label} ${extra}`); }
  };
  const done = () => {
    console.log(`\n${pass} pass, ${fail} fail`);
    if (fail) process.exit(1);
  };
  return { ok, done };
}
