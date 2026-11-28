// 探查剪映 draft_content.json 结构，找出帧级空镜边界的可解析性
// 用法: node scripts/probe-jianying-draft.mjs [草稿目录]

import fs from 'node:fs';
import path from 'node:path';

const root = process.argv[2] || 'D:\\JianyingPro Drafts';

function pickDraft() {
  const entries = fs.readdirSync(root, { withFileTypes: true })
    .filter(e => e.isDirectory() && !e.name.startsWith('.') && !/Presets/i.test(e.name));
  // 优先选 draft_content.json 最大的（内容最丰富）
  const withFile = entries
    .map(e => {
      const f = path.join(root, e.name, 'draft_content.json');
      return fs.existsSync(f) ? { dir: path.join(root, e.name), name: e.name, size: fs.statSync(f).size } : null;
    })
    .filter(Boolean)
    .sort((a, b) => b.size - a.size);
  return withFile;
}

const candidates = pickDraft();
console.log('=== 候选草稿 (按 draft_content.json 大小排序) ===');
for (const c of candidates) {
  console.log(`  ${(c.size / 1024).toFixed(1).padStart(8)} KB  ${c.name}`);
}

if (!candidates.length) { console.log('没有找到带 draft_content.json 的草稿'); process.exit(1); }

const target = candidates[0];
console.log(`\n=== 解析: ${target.name} ===`);
const raw = fs.readFileSync(path.join(target.dir, 'draft_content.json'), 'utf8');
const doc = JSON.parse(raw);

console.log('\n--- 顶层字段 ---');
console.log(Object.keys(doc).join(', '));

const durationUs = doc.duration ?? doc.tracks?.[0]?.segments?.at(-1)?.target_timerange?.start ?? 0;
console.log(`\n总时长: ${(durationUs / 1e6).toFixed(3)} 秒`);

const canvas = doc.canvas_config || {};
console.log(`画布: ${canvas.width} x ${canvas.height}  ratio=${canvas.ratio}`);

console.log('\n--- 轨道 (tracks) ---');
const tracks = doc.tracks || [];
tracks.forEach((t, i) => {
  const segs = t.segments || [];
  const matCount = (t.materials || []).length;
  console.log(`  [${String(i).padStart(2)}] type=${String(t.type).padEnd(6)} segments=${String(segs.length).padStart(3)}  materials=${matCount}  flag=${t.flag ?? ''}  attribute=${t.attribute ?? ''}`);
});

// 素材表概览
console.log('\n--- 素材表 (materials) ---');
const MAT_KEYS = ['videos', 'photos', 'texts', 'audios', 'stickers', 'canvases', 'images', 'effects', 'transitions', 'material_animations', 'sound_channel_mappings', 'speeds', 'placeholders'];
for (const k of MAT_KEYS) {
  if (Array.isArray(doc.materials?.[k])) {
    console.log(`  ${k.padEnd(22)} ${String(doc.materials[k].length).padStart(4)} 个`);
  }
}
console.log('  materials 全部键:', Object.keys(doc.materials || {}).join(', '));

// 详细看最主要的视频轨
const videoTracks = tracks.filter(t => t.type === 'video');
console.log(`\n--- 视频轨详细 (共 ${videoTracks.length} 条) ---`);
videoTracks.forEach((t, ti) => {
  console.log(`\n### 视频轨 #${ti}  segments=${(t.segments || []).length}`);
  (t.segments || []).forEach((s, si) => {
    const tr = s.target_timerange || {};
    const sr = s.source_timerange || {};
    const start = tr.start ?? 0, dur = tr.duration ?? 0;
    const vid = s.material_id;
    const mat = (doc.materials?.videos || []).find(m => m.id === vid);
    const matName = mat?.material_name ?? mat?.path?.split(/[\\/]/).pop() ?? '(未知)';
    const segType = mat?.type ?? '';
    const extra = [
      `源入点=${((sr.start ?? 0) / 1e6).toFixed(3)}s`,
      `源时长=${((sr.duration ?? 0) / 1e6).toFixed(3)}s`,
      `变速=${s.speed ?? 1}`,
      mat?.width ? `${mat.width}x${mat.height}` : '',
      mat?.material_name ? '' : (mat?.path ? 'path:' + mat.path.split(/[\\/]/).pop() : ''),
    ].filter(Boolean).join('  ');
    console.log(`  [${String(si).padStart(2)}] 时间轴 ${(start / 1e6).toFixed(3)}s → ${((start + dur) / 1e6).toFixed(3)}s  (时长 ${(dur / 1e6).toFixed(3)}s)  type=${segType}  ${matName}`);
    console.log(`       ${extra}`);
  });
});

// 文本（字幕）轨
const textTracks = tracks.filter(t => t.type === 'text');
console.log(`\n--- 文本/字幕轨 (共 ${textTracks.length} 条) ---`);
textTracks.forEach((t, ti) => {
  const segs = t.segments || [];
  console.log(`  轨 #${ti}: ${segs.length} 条字幕`);
  segs.slice(0, 3).forEach((s, si) => {
    const tr = s.target_timerange || {};
    const mat = (doc.materials?.texts || []).find(m => m.id === s.material_id);
    const content = mat?.content ? JSON.parse(mat.content || '{}') : {};
    const txt = content.text ?? '(无法解析)';
    const styles = content.styles ? Object.keys(content.styles).length : 0;
    console.log(`    [${si}] ${(tr.start / 1e6).toFixed(3)}s → ${((tr.start + tr.duration) / 1e6).toFixed(3)}s  文字="${String(txt).slice(0, 30)}"  样式数=${styles}`);
  });
});

// 字幕样式细节（决定能不能读出字体/字号/颜色）
const firstText = doc.materials?.texts?.[0];
if (firstText) {
  console.log('\n--- 首条字幕的完整结构 (键) ---');
  console.log(Object.keys(firstText).join(', '));
  try {
    const c = JSON.parse(firstText.content || '{}');
    console.log('\ncontent 结构:');
    console.log(JSON.stringify(c, null, 2).slice(0, 3000));
  } catch (e) { console.log('content 解析失败:', e.message); }
}

console.log('\n=== 结论 ===');
console.log(`可解析: 是   轨数=${tracks.length}   时长=${(durationUs / 1e6).toFixed(2)}s`);
