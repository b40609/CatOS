/** 這個頁面實際連的本機服務；埠可以用 start.bat -Port 換掉，不能寫死 8770。 */
export function serviceHost(): string {
  return (typeof window !== "undefined" && window.location?.host) || "127.0.0.1:8770";
}
