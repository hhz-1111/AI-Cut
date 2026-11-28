// 逐个检查剪映草稿的可解析性：区分明文 JSON 与加密草稿
// 用法: node scripts/probe-jianying-drafts.mjs [草稿根目录]

import fs from 'node:fs';
import path from 'node:path';

const root = process.argv[2] || 'D:\\JianyingPro Drafts';
const out = [];
const log = (...a) => out.push(a.join(' '));

function isJsonText(buf) {
  // 跳过 UTF-8 BOM 与空白，看第一个非空字符
  let i = 0;
  if (buf.length >= 3 && buf[0] === 0xEF && buf[1] === 0xBB && buf[2] === 0xBF) i = 3;
  while (i < buf.length && (buf[i] === 0x20 || buf[i] === 0x09 || buf[i] === 0x0A || buf[i] === 0x0D)) i++;
  return buf[i] === 0x7B || buf[i] === 0x5B; // { or [
}

function head(buf, n = 60) {
  return buf.subarray(0, n).toString('utf8').replace(/[\u0000-\u001f]/g, '.');
}

const drafts = fs.readdirSync(root, { withFileTypes: true })
  .filter(e => e.isDirectory() && !e.name.startsWith('.') && !/Presets|subdraft|Timelines/i.test(e.name))
  .map(e => path.join(root, e.name))
  .filter(d => fs.existsSync(path.join(d, 'draft_content.json')));

log(`扫描到 ${drafts.length} 个草稿\n`);

for (const d of drafts) {
  const name = path.basename(d);
  const f = path.join(d, 'draft_content.json');
  const buf = fs.readFileSync(f);
  const plain = isJsonText(buf);

  log('='.repeat(90));
  log(`草稿: ${name}`);
  log(`  draft_content.json: ${(buf.length / 1024).toFixed(1)} KB  明文JSON=${plain}`);
  log(`  头部: ${head(buf, 80)}`);

  // 目录中的其他候选索引文件
  const others = ['draft_meta_info.json', 'draft.extra', 'attachment_editing.json',
                  'draft_virtual_store.json', 'draft_biz_config.json', 'draft_settings',
                  'timeline_layout.json', 'key_value.json'];
  const avail = [];
  for (const o of others) {
    const p = path.join(d, o);
    if (fs.existsSync(p)) {
      const b = fs.readFileSync(p);
      avail.push(`${o}(${(b.length / 1024).toFixed(1)}KB,${isJsonText(b) ? '明文' : '非明文'})`);
    }
  }
  log(`  同级文件: ${avail.join('  ')}`);

  // Timelines 子目录
  const tl = path.join(d, 'Timelines');
  if (fs.existsSync(tl)) {
    const tls = fs.readdirSync(tl, { withFileTypes: true }).filter(e => e.isDirectory());
    log(`  Timelines/: ${tls.length} 个时间线`);
    for (const t of tls.slice(0, 3)) {
      const inner = fs.readdirSync(path.join(tl, t.name), { withFileTypes: true })
        .filter(e => e.isFile())
        .map(e => {
          const p = path.join(tl, t.name, e.name);
          const b = fs.readFileSync(p);
          return `${e.name}(${(b.length / 1024).toFixed(1)}KB,${isJsonText(b) ? '明文' : '非明文'})`;
        });
      log(`      ${t.name.slice(0, 8)}: ${inner.join('  ')}`);
    }
  }

  // 如果是明文，尝试解析并输出关键统计
  if (plain) {
    try {
      const doc = JSON.parse(buf.toString('utf8'));
      const tracks = doc.tracks || [];
      const totalDur = doc.duration ?? 0;
      log(`  ✅ 解析成功: 时长=${(totalDur / 1e6).toFixed(2)}s  画布=${doc.canvas_config?.width}x${doc.canvas_config?.height}  轨数=${tracks.length}`);
      for (const t of tracks) {
        const n = (t.segments || []).length;
        if (n) log(`       轨 type=${String(t.type).padEnd(6)} segments=${n}`);
      }
      const mats = doc.materials || {};
      const counts = Object.entries(mats).filter(([, v]) => Array.isArray(v) && v.length)
        .map(([k, v]) => `${k}:${v.length}`).join('  ');
      log(`       素材: ${counts}`);
      // 保存一份到工作区供后续分析
      const safe = name.replace(/[^\w\u4e00-\u9fa5-]/g, '_').slice(0, 40);
      const dst = path.join('D:\\deepseek\\Cut\\samples', `${safe}.draft.json`);
      fs.mkdirSync(path.dirname(dst), { recursive: true });
      fs.writeFileSync(dst, JSON.stringify(doc, null, 1), 'utf8');
      log(`       → 已导出到 samples/${path.basename(dst)}`);
    } catch (e) {
      log(`  ❌ 明文但解析失败: ${e.message}`);
    }
  } else {
    log(`  ❌ 加密/二进制，无法直接解析`);
  }
}

fs.writeFileSync('D:\\deepseek\\Cut\\scripts\\probe-drafts-out.txt', out.join('\n'), 'utf8');
console.log(out.join('\n'));
