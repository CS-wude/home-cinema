function origin(input) {
  const url = new URL(input.trim());
  if (
    url.protocol !== "https:" ||
    url.username ||
    url.password ||
    url.pathname !== "/" ||
    url.search ||
    url.hash
  )
    throw Error("请输入 HTTPS 服务器地址");
  return url.origin;
}
function localPath(server, path) {
  const target = new URL(path, server);
  if (
    target.origin !== server ||
    !path.startsWith("/api/v1/") ||
    !target.pathname.startsWith("/api/v1/") ||
    target.username ||
    target.password
  )
    throw Error("无效的媒体地址");
  return target.href;
}
function scope(mode, input) {
  if (["future", "all_regular"].includes(mode)) return { mode };
  const parts = input.trim().split(/[,， ]+/);
  if (mode === "seasons" && parts.every((p) => /^\d+$/.test(p)))
    return { mode, seasons: parts.map(Number) };
  if (mode === "episodes" && parts.every((p) => /^\d+x\d+$/.test(p)))
    return {
      mode,
      episodes: parts.map((p) => {
        const [season, episode] = p.split("x").map(Number);
        return { season, episode, order: "aired" };
      }),
    };
  throw Error("季填数字，集填 1x2，多个用逗号分隔");
}
module.exports = { origin, localPath, scope };
