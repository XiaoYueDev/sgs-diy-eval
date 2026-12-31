#!/usr/bin/env node
// 潮灯夜适配器：用潮灯夜仓库自带的电脑对局引擎跑身份局，输出统一规范（eval/SPEC.md）的逐座位记录 CSV，交给 eval/score.py 计分。
// 用法：node eval/adapters/chaodengye_seats.js <chaodengye 仓库目录> --games 24000 [--players 8] [--seed 20261231] [--shard 0/4] --out seats.csv [--meta meta.json]
// 规范要求：身份和角色都随机发、不走选将（DRAFT=0）；平局和卡死局记为超时（timeout=1），不计胜负。
const path = require('path'), fs = require('fs'), {execSync} = require('child_process');
const argv = process.argv.slice(2), dir = path.resolve(argv[0] || '.');
const opt = (k, d) => { const i = argv.indexOf('--' + k); return i > 0 ? argv[i + 1] : d; };
const N = +opt('games', 24000), S = +opt('players', 8), SEED = +opt('seed', 20261231), out = opt('out'), metaOut = opt('meta');
const [si, sk] = (opt('shard', '0/1')).split('/').map(Number), STEP_CAP = 60000;
if (!out) { console.error('缺少 --out'); process.exit(2); }
require(path.join(dir, 'js/engine.js')); require(path.join(dir, 'js/heroes.js')); require(path.join(dir, 'js/think.js'));
const CD = globalThis.CD; CD.THINK.ms = 30;
const git = c => { try { return execSync('git ' + c, {cwd: dir, encoding: 'utf8'}).trim(); } catch (e) { return null; } };
const csvq = s => /[",\n]/.test(s) ? '"' + String(s).replace(/"/g, '""') + '"' : String(s);
(async () => {
  const lines = ['game,seat,hero_id,hero_name,role,won,timeout'];
  let done = 0, timeouts = 0, errors = 0;
  for (let g = si; g < N; g += sk) {
    // 每局种子只由总种子和局号决定，分片跑和单进程跑结果一样
    let x = (SEED * 7919 + g * 104729 + 13) % 2147483648; const rnd = () => (x = (x * 1103515245 + 12345) % 2147483648) / 2147483648;
    const sh = a => { for (let i = a.length - 1; i > 0; i--) { const j = rnd() * (i + 1) | 0; [a[i], a[j]] = [a[j], a[i]]; } return a; };
    const roles = sh(CD.SETUPS[S].slice()), heroes = sh(CD.HERO_IDS.slice()).slice(0, S);
    let steps = 0, timeout = false;
    const G = new CD.Game({roles, heroes, seed: SEED + g, human: -1, hard: false, scout: true, io: {ev() { if (++steps > STEP_CAP) throw Error('卡死'); }}});
    try { await G.run(); } catch (e) { if (!String(e.message).includes('卡死')) errors++; timeout = true; }
    if (!G.over || G.over.side === 'draw') timeout = true;
    if (timeout) timeouts++;
    for (const p of G.ps) lines.push([`${SEED}-${g}`, p.i, p.id || heroes[p.i], csvq(p.n), p.role, timeout ? 0 : (G.won(p) ? 1 : 0), timeout ? 1 : 0].join(','));
    if (++done % 1000 === 0) console.error(`${done} 局`);
  }
  fs.writeFileSync(out, lines.join('\n') + '\n');
  if (metaOut) fs.writeFileSync(metaOut, JSON.stringify({
    engine: 'chaodengye', commit: git('rev-parse --short HEAD'), dirty: !!git('status --porcelain --untracked-files=no'),
    players: S, draft: 0, seed: SEED, games: N, shard: `${si}/${sk}`, ai: 'think.js 普通难度', stepCap: STEP_CAP, errors,
    roleNames: {keeper: '掌灯人', guard: '护灯使', snuff: '熄灯客', loner: '独行者'}}, null, 1));
  console.error(`完成 ${done} 局，超时/平局 ${timeouts}，异常 ${errors}`);
  process.exit(0);
})();
