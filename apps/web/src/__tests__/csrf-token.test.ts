import { beforeEach, describe, expect, it } from "vitest";
import { getCsrfToken, setCsrfToken } from "../api/client";

function setCookie(name: string, value: string) {
  document.cookie = name + "=" + encodeURIComponent(value) + "; path=/";
}

function clearCookie(name: string) {
  document.cookie = name + "=; path=/; max-age=0";
}

describe("getCsrfToken 携带通道", () => {
  beforeEach(() => {
    clearCookie("atlas_csrf");
    sessionStorage.clear();
  });

  it("优先读取非 HttpOnly 的 atlas_csrf cookie", () => {
    setCookie("atlas_csrf", "tok-from-cookie");
    expect(getCsrfToken()).toBe("tok-from-cookie");
  });

  it("cookie 优先于 sessionStorage（跨标签页重登录后旧标签页仍有效）", () => {
    setCsrfToken("tok-old-login");
    setCookie("atlas_csrf", "tok-new-login");
    expect(getCsrfToken()).toBe("tok-new-login");
  });

  it("cookie 不可用时回退 sessionStorage", () => {
    setCsrfToken("tok-storage");
    expect(getCsrfToken()).toBe("tok-storage");
  });

  it("两个通道均无令牌时返回 null", () => {
    expect(getCsrfToken()).toBeNull();
  });
});
