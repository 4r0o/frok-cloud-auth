import { spawn, exec } from 'child_process';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

// Program directory is the original untouched repo folder
export const PROGRAM_DIR = path.resolve(__dirname, '../../program');
export const WORKSPACE_DIR = path.resolve(__dirname, '../workspace');

if (!fs.existsSync(WORKSPACE_DIR)) {
  fs.mkdirSync(WORKSPACE_DIR, { recursive: true });
}

/**
 * Execute a command as a child process and return stdout/stderr
 */
function execAsync(cmd, options = {}) {
  return new Promise((resolve, reject) => {
    exec(cmd, options, (err, stdout, stderr) => {
      if (err) {
        resolve({ ok: false, error: err.message, stderr, stdout });
      } else {
        resolve({ ok: true, stdout, stderr });
      }
    });
  });
}

/**
 * Spawns python -m oqm [args] within the read-only program directory.
 * Streams stdout and stderr line-by-line to onLog callback.
 *
 * Security: shell:false (default) so args are never interpreted by the shell.
 * This prevents command injection through filenames or patch IDs.
 */
export function spawnOqm(args, onLog = () => {}) {
  return new Promise((resolve, reject) => {
    onLog({ type: 'start', cmd: `python -m oqm ${args.join(' ')}` });

    // shell: false (the default) — each element in args is passed as-is to the
    // OS, no shell metacharacter expansion, no injection risk.
    const py = spawn('python', ['-m', 'oqm', ...args], {
      cwd: PROGRAM_DIR,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      shell: false
    });

    let stdoutData = '';
    let stderrData = '';

    py.stdout.on('data', (chunk) => {
      const text = chunk.toString('utf-8');
      stdoutData += text;
      text.split('\n').filter(Boolean).forEach(line => {
        onLog({ type: 'stdout', text: line.trimEnd() });
      });
    });

    py.stderr.on('data', (chunk) => {
      const text = chunk.toString('utf-8');
      stderrData += text;
      text.split('\n').filter(Boolean).forEach(line => {
        onLog({ type: 'stderr', text: line.trimEnd() });
      });
    });

    py.on('error', (err) => {
      onLog({ type: 'error', error: err.message });
      reject(err);
    });

    py.on('close', (code) => {
      onLog({ type: 'finish', exitCode: code });
      resolve({
        code,
        success: code === 0,
        stdout: stdoutData,
        stderr: stderrData
      });
    });
  });
}

/**
 * Get comprehensive environment health check: Python, FFmpeg, OQM version
 */
export async function getSystemHealth() {
  const pyCheck = await execAsync('python --version');
  const ffCheck = await execAsync('ffmpeg -version');
  const oqmCheck = await execAsync('python -m oqm --version', { cwd: PROGRAM_DIR });

  let ffmpegVersion = null;
  if (ffCheck.ok && ffCheck.stdout) {
    const match = ffCheck.stdout.match(/ffmpeg version ([^\s]+)/i);
    ffmpegVersion = match ? match[1] : 'Installed';
  }

  return {
    python: {
      available: pyCheck.ok,
      version: pyCheck.stdout ? pyCheck.stdout.trim() : pyCheck.error
    },
    ffmpeg: {
      available: ffCheck.ok,
      version: ffmpegVersion
    },
    oqm: {
      available: oqmCheck.ok,
      version: oqmCheck.stdout ? oqmCheck.stdout.trim() : 'Unknown'
    },
    workspacePath: WORKSPACE_DIR,
    programPath: PROGRAM_DIR
  };
}

/**
 * Returns available patch catalog and profiles directly from OQM
 */
export async function getPatchCatalog() {
  const result = await spawnOqm(['patches']);
  const lines = result.stdout.split('\n');
  const patches = [];
  let current = null;

  for (let line of lines) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (!line.startsWith('    ') && line.startsWith('  ')) {
      if (current) patches.push(current);
      current = { id: trimmed, summary: '', seenIn: '', evidence: '', profiles: [] };
    } else if (current) {
      if (trimmed.startsWith('what:')) current.summary = trimmed.replace('what:', '').trim();
      else if (trimmed.startsWith('seen in:')) current.seenIn = trimmed.replace('seen in:', '').trim();
      else if (trimmed.startsWith('evidence:')) current.evidence = trimmed.replace('evidence:', '').trim();
      else if (trimmed.startsWith('profiles:')) current.profiles = trimmed.replace('profiles:', '').split(',').map(s => s.trim()).filter(Boolean);
    }
  }
  if (current) patches.push(current);

  return {
    profiles: {
      minimal: { name: 'Preset C (Decoy Only)', description: 'Recommended default. Decoy audio + faststart with fewest file changes.', code: 'C' },
      reference: { name: 'Preset B (Full Method)', description: 'All 8 patches applied (decoy audio, zero timestamps, strip free, VOID pad, etc.).', code: 'B' },
      structure: { name: 'Structure Fix', description: 'Container structure fixes without decoy audio clone.', code: 'D' },
      none: { name: 'Faststart Only (Control)', description: 'Baseline faststart container re-order.', code: 'control' }
    },
    catalog: patches
  };
}

/**
 * Inspect video atoms and streams
 */
export async function inspectVideo(filePath) {
  const result = await spawnOqm(['inspect', filePath]);
  const lines = result.stdout.split('\n');
  
  const atomTree = [];
  const streams = [];
  let mode = 'tree';

  for (let rawLine of lines) {
    const line = rawLine.trimEnd();
    if (line.trim().startsWith('#')) {
      mode = 'streams';
    }
    if (mode === 'tree' && line.trim()) {
      atomTree.push(line);
    } else if (mode === 'streams' && line.trim()) {
      streams.push(line.trim());
    }
  }

  return {
    raw: result.stdout,
    atomTree,
    streams,
    success: result.success
  };
}

/**
 * Run verification check between original and patched file
 */
export async function verifyVideo(originalPath, patchedPath, onLog) {
  const result = await spawnOqm(['verify', originalPath, patchedPath], onLog);
  const checks = [];
  const lines = result.stdout.split('\n');

  for (const line of lines) {
    const match = line.match(/^\s*\[(PASS|WARN|FAIL)\]\s+([^0-9\s].*?)\s{2,}(.*)$/);
    if (match) {
      checks.push({
        status: match[1],
        check: match[2].trim(),
        details: match[3].trim()
      });
    }
  }

  return {
    success: result.success,
    checks,
    output: result.stdout
  };
}
