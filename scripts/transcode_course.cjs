// Offline only. Rebuild from captured Chrome frames or combine two separate runs.
// node scripts/transcode_course.cjs .runtime/run [tech|admin]
// node scripts/transcode_course.cjs .runtime/new-mix .runtime/tech-run .runtime/admin-run
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const runtime = fs.realpathSync(path.resolve(__dirname, '../.runtime'));
const ffmpeg = path.join(runtime, 'browser/node_modules/@ffmpeg-installer/win32-x64/ffmpeg.exe');
const scenes = ['tech', 'admin'];

// Only work under .runtime. Do not follow a link into another workspace or outputs.
function directory(value, create = false) {
  const dir = path.resolve(value);
  const relative = path.relative(runtime, dir);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative))
    throw Error('请选择 .runtime 内独立的录屏目录');
  let current = runtime;
  for (const component of relative.split(path.sep)) {
    current = path.join(current, component);
    if (!fs.existsSync(current) && create) fs.mkdirSync(current);
    const stat = fs.lstatSync(current);
    if (!stat.isDirectory() || stat.isSymbolicLink()) throw Error('录屏目录无效');
  }
  return dir;
}
function read(dir, name) {
  const file = path.join(dir, name);
  if (!fs.lstatSync(file).isFile()) throw Error('缺少录屏文件');
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}
function run(dir, inputs, options, output, list) {
  const tmp = fs.mkdtempSync(path.join(dir, '.encode-'));
  try {
    const file = path.join(tmp, 'video.mp4');
    const result = spawnSync(
      ffmpeg,
      [
        '-hide_banner',
        '-nostdin',
        '-loglevel',
        'error',
        '-f',
        'concat',
        '-safe',
        '1',
        '-i',
        inputs,
        ...options,
        '-movflags',
        '+faststart',
        file,
      ],
      { cwd: dir, encoding: 'utf8', windowsHide: true },
    );
    if (result.status !== 0) throw Error('转码失败，已保留原始录屏。' + (result.stderr || '').slice(-450));
    fs.renameSync(file, path.join(dir, output));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
    if (list) fs.unlinkSync(list);
  }
}
function encode(root, scene) {
  const dir = directory(path.join(root, scene));
  const info = read(dir, 'summary.json');
  if (info.scene !== scene || !info.success || info.submissions !== 1 || !info.confirmed)
    throw Error(`${scene} 录制未完成，不能作为成功场景转码`);
  const frames = directory(path.join(dir, 'frames'));
  const durations = read(dir, 'timeline.json');
  if (!Array.isArray(durations) || !durations.length) throw Error('时间线为空');
  const names = durations.map((ms, index) => {
    const name = `${String(index).padStart(6, '0')}.jpg`;
    if (!Number.isInteger(ms) || ms < 1 || ms > 15000 || !fs.lstatSync(path.join(frames, name)).isFile())
      throw Error('录屏帧或时间线无效');
    return `file frames/${name}\nduration ${(ms / 1000).toFixed(3)}\n`;
  });
  // concat needs a final timestamp to retain the last screen's reading time.
  const list = `frames-${process.pid}.txt`;
  fs.writeFileSync(path.join(dir, list), names.join('') + names.at(-1).split('\n')[0] + '\n', { flag: 'wx' });
  run(
    dir,
    list,
    [
      '-an',
      '-vf',
      'fps=25,scale=1344:756:flags=lanczos,setsar=1',
      '-c:v',
      'libx264',
      '-pix_fmt',
      'yuv420p',
      '-crf',
      '16',
      '-preset',
      'veryfast',
      '-threads',
      '4',
    ],
    'scene.mp4',
    path.join(dir, list),
  );
  console.log(`${scene} 已编码，约 ${(durations.reduce((a, b) => a + b, 0) / 1000).toFixed(1)} 秒`);
}
function merge(root, sources = [root, root]) {
  const temp = fs.mkdtempSync(path.join(root, '.join-'));
  try {
    for (const [i, scene] of scenes.entries()) {
      const dir = directory(path.join(sources[i], scene));
      const summary = read(dir, 'summary.json');
      const video = path.join(dir, 'scene.mp4');
      if (!summary.success || summary.scene !== scene || !fs.lstatSync(video).isFile())
        throw Error(`${scene} 缺少成功片段`);
      // Avoid quoting caller-supplied paths in a concat manifest.
      fs.copyFileSync(video, path.join(temp, scene + '.mp4'));
    }
    fs.writeFileSync(path.join(temp, 'scenes.txt'), 'file tech.mp4\nfile admin.mp4\n');
    run(temp, 'scenes.txt', ['-c', 'copy'], 'course.mp4');
    fs.renameSync(path.join(temp, 'course.mp4'), path.join(root, 'course.mp4'));
    console.log('双场景成片已保存至', path.join(root, 'course.mp4'));
  } finally {
    fs.rmSync(temp, { recursive: true, force: true });
  }
}
module.exports = { directory, encode, merge, ffmpeg };
if (require.main === module) {
  const args = process.argv.slice(2);
  if (args.length === 1 && args[0] === '--help') {
    console.log('重编录屏目录 [tech|admin]，或合并到新目录 <新目录> <技术部录屏目录> <行政部录屏目录>');
  } else
    try {
      if (args.length === 3) {
        const sources = args.slice(1).map((p) => directory(p));
        const root = directory(args[0], true);
        if (fs.readdirSync(root).length) throw Error('请为合并结果指定空目录');
        for (const [i, scene] of scenes.entries())
          if (!fs.existsSync(path.join(sources[i], scene, 'scene.mp4'))) encode(sources[i], scene);
        merge(root, sources);
      } else if (args.length === 1 || (args.length === 2 && scenes.includes(args[1]))) {
        const root = directory(args[0]);
        for (const item of args[1] ? [args[1]] : scenes) encode(root, item);
        if (!args[1]) merge(root);
      } else throw Error('用法见 node scripts/transcode_course.cjs --help');
    } catch (e) {
      console.error(e.message);
      process.exitCode = 1;
    }
}
