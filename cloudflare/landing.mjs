// Public landing page for luckycat.peak-lake.com. The origin continues to handle the workbench.
const HTML = `<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>招财猫 LuckyCat · A 股与 ETF 持仓复盘</title>
<meta name="description" content="招财猫是一款开源的 A 股与 ETF 持仓复盘工具。把行情、持仓和研究理由放在一起看，默认使用模拟台账，不会自动下单。">
<link rel="canonical" href="https://luckycat.peak-lake.com/">
<style>
:root{color-scheme:light;--ink:#271c1a;--muted:#65564f;--red:#852e2b;--deep:#561815;--gold:#b58439;--line:#e8dace;--paper:#fffdf8;--page:#faf5ec}
*{box-sizing:border-box}body{margin:0;background:var(--page);color:var(--ink);font-family:system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.65}a{color:inherit}a:focus-visible{outline:3px solid #a05c1f;outline-offset:4px}
.wrap{width:min(1120px,calc(100% - 40px));margin:auto}header{border-bottom:1px solid var(--line)}.nav{min-height:76px;display:flex;align-items:center;justify-content:space-between;gap:16px}.brand{display:flex;align-items:center;gap:10px;font-weight:760;text-decoration:none}.brand svg{width:34px;height:34px}.brand span{letter-spacing:.025em}
.cta{display:inline-flex;align-items:center;justify-content:center;min-height:44px;border-radius:10px;padding:10px 18px;text-decoration:none;font-size:.95rem;font-weight:700;border:1px solid var(--red);color:var(--red);background:transparent}.cta:hover{background:#f5e8db}.solid{background:var(--red);color:var(--paper)}.solid:hover{background:var(--deep)}
.hero{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,.85fr);align-items:center;gap:clamp(30px,7vw,92px);padding:clamp(50px,9vw,100px) 0}.eyebrow{color:var(--red);font-weight:750;font-size:.84rem;letter-spacing:.09em}.hero h1{line-height:1.15;font-size:clamp(2.35rem,6.8vw,5rem);letter-spacing:-.065em;margin:12px 0 18px}.lead{max-width:33em;font-size:clamp(1rem,2.3vw,1.2rem);color:var(--muted);margin:0 0 28px}.actions{display:flex;flex-wrap:wrap;gap:10px}
.mock{padding:clamp(20px,4vw,30px);border:1px solid #9d5445;border-radius:20px;background:linear-gradient(133deg,#4c1918,#6c2421 60%,#792c27);color:#fff0db;box-shadow:0 17px 46px #511b1923}.mock-head{display:flex;gap:12px;align-items:center;font-weight:750}.mock-head svg{width:43px;height:43px}.mock .micro{display:block;color:#f8cd8d;font-size:.76rem;font-weight:650;letter-spacing:.045em}.mock ol{padding:0;list-style:none;display:grid;gap:8px;margin:20px 0 0}.mock li{display:flex;gap:12px;align-items:baseline;padding:9px 12px;background:#ffffff0c;border:1px solid #ffffff2a;border-radius:9px}.mock li b{color:#f8cd8d;font-size:.78rem}
.features{padding:0 0 56px}.features h2{font-size:clamp(1.5rem,3.8vw,2.05rem);margin:0 0 14px}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:13px}.tile{background:var(--paper);border:1px solid var(--line);border-radius:12px;padding:19px}.tile h3{margin:0 0 5px;font-size:1.05rem}.tile p{margin:0;color:var(--muted);font-size:.95rem}.note{margin:18px 0 0;color:var(--muted);font-size:.88rem}footer{border-top:1px solid var(--line);padding:22px 0;color:var(--muted);font-size:.88rem}footer a{color:var(--red)}
@media(max-width:740px){.hero{grid-template-columns:1fr;gap:28px;padding:44px 0 36px}.grid{grid-template-columns:1fr}.features{padding-bottom:36px}.wrap{width:min(1120px,calc(100% - 32px))}.nav{min-height:68px}}
</style></head>
<body><header><nav class="wrap nav" aria-label="主导航"><a class="brand" href="/"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" aria-hidden="true">
<rect width="64" height="64" rx="15" fill="#842C29"/>
<path fill="#FFF0D7" d="M12 32.5V16.8c0-1.4 1.6-2.1 2.7-1.2l8.8 7.4c2-.5 4.1-.8 6.4-.8s4.4.3 6.4.8l8.9-7.4c1.1-.9 2.7-.2 2.7 1.2v15.7c1.2 2.1 1.8 4.3 1.8 6.7 0 8.6-7.7 13.3-19.8 13.3S10 47.8 10 39.2c0-2.4.7-4.6 2-6.7Z"/>
<path d="M19.4 35.9q2.5-2.8 5 0m9.2 0q2.5-2.8 5 0M25.8 42.1q2.1 2.8 4.2 0 2.1 2.8 4.2 0" fill="none" stroke="#842C29" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M41 52.3c1.4-4.8 2-9.2 1.8-13.1l-.4-3.7c-.2-1.8.6-3.2 2.1-3.4.9-.1 1.6.3 2 1.2l.1-2.3c.1-1.6 1.1-2.7 2.6-2.7s2.5 1.1 2.6 2.7l.1 2.2c.4-.8 1.1-1.2 2-1.1 1.5.2 2.2 1.5 2 3.3l-.4 3.9c-.6 5-1.7 9.4-3.7 13.6-1 2.1-3.2 3.1-5.6 3.1-2.2 0-4-.9-5.2-2.4Z" fill="#EDBC68" stroke="#842C29" stroke-width="2.25" stroke-linejoin="round"/>
<path d="M46.9 41c0-1.6 2.9-3.4 4-3.4 1.3 0 2.2 1.7 2.2 3 0 1.7-1.2 2.4-3.1 2.4-1.8 0-3.1-.5-3.1-2Z" fill="#842C29" opacity=".85"/>
</svg><span>招财猫 LuckyCat</span></a><a class="cta" href="/login">登录</a></nav></header>
<main class="wrap"><section class="hero" aria-labelledby="headline"><div>
<p class="eyebrow">开源 · A 股与 ETF · 持仓复盘</p>
<h1 id="headline">持仓怎么变，<br>先把理由看清楚。</h1>
<p class="lead">招财猫把行情、持仓和研究理由放在一张工作台里。用多智能体整理变化和风险，帮你复盘自己的判断。</p>
<div class="actions"><a class="cta solid" href="/login">进入工作台 <span aria-hidden="true">&nbsp;↗</span></a><a class="cta" href="https://github.com/BiuBiuHu/LuckyCat">查看开源代码</a></div></div>
<aside class="mock" aria-label="示意：一次持仓复盘的结构"><div class="mock-head"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" aria-hidden="true">
<rect width="64" height="64" rx="15" fill="#842C29"/>
<path fill="#FFF0D7" d="M12 32.5V16.8c0-1.4 1.6-2.1 2.7-1.2l8.8 7.4c2-.5 4.1-.8 6.4-.8s4.4.3 6.4.8l8.9-7.4c1.1-.9 2.7-.2 2.7 1.2v15.7c1.2 2.1 1.8 4.3 1.8 6.7 0 8.6-7.7 13.3-19.8 13.3S10 47.8 10 39.2c0-2.4.7-4.6 2-6.7Z"/>
<path d="M19.4 35.9q2.5-2.8 5 0m9.2 0q2.5-2.8 5 0M25.8 42.1q2.1 2.8 4.2 0 2.1 2.8 4.2 0" fill="none" stroke="#842C29" stroke-width="2.25" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M41 52.3c1.4-4.8 2-9.2 1.8-13.1l-.4-3.7c-.2-1.8.6-3.2 2.1-3.4.9-.1 1.6.3 2 1.2l.1-2.3c.1-1.6 1.1-2.7 2.6-2.7s2.5 1.1 2.6 2.7l.1 2.2c.4-.8 1.1-1.2 2-1.1 1.5.2 2.2 1.5 2 3.3l-.4 3.9c-.6 5-1.7 9.4-3.7 13.6-1 2.1-3.2 3.1-5.6 3.1-2.2 0-4-.9-5.2-2.4Z" fill="#EDBC68" stroke="#842C29" stroke-width="2.25" stroke-linejoin="round"/>
<path d="M46.9 41c0-1.6 2.9-3.4 4-3.4 1.3 0 2.2 1.7 2.2 3 0 1.7-1.2 2.4-3.1 2.4-1.8 0-3.1-.5-3.1-2Z" fill="#842C29" opacity=".85"/>
</svg><div><span class="micro">工作台结构示意 · 非实时信号</span>一次持仓复盘</div></div>
<ol><li><b>01</b><span>有哪些持仓和行情变化</span></li><li><b>02</b><span>哪些理由和风险值得复查</span></li><li><b>03</b><span>把判断留在模拟台账里</span></li></ol></aside></section>
<section class="features" aria-labelledby="features"><h2 id="features">在工作台里可以做什么</h2><div class="grid">
<article class="tile"><h3>按持仓做复盘</h3><p>把 A 股与 ETF 的持仓和行情放在一起，查看哪些变化值得跟进。</p></article>
<article class="tile"><h3>追问研究理由</h3><p>用对话继续查一个标的，核对信号背后的理由和风险。</p></article>
<article class="tile"><h3>用模拟台账留记录</h3><p>默认使用纸面台账，不会自动实盘下单。</p></article>
</div><p class="note">研究信息可能有误，不构成投资建议。</p></section></main>
<footer><div class="wrap">LuckyCat · 招财猫 · <a href="https://github.com/BiuBiuHu/LuckyCat/blob/main/LICENSE">MIT 开源许可证</a></div></footer></body></html>
`;

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname !== "/" || !["GET", "HEAD"].includes(request.method)) {
      if (url.hostname === "luckycat.peak-lake.com") return fetch(request);
      return new Response("Not Found", { status: 404 });
    }
    return new Response(request.method === "HEAD" ? null : HTML, {
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "public, max-age=120",
        "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
        "referrer-policy": "strict-origin-when-cross-origin",
        "x-content-type-options": "nosniff"
      }
    });
  }
};
