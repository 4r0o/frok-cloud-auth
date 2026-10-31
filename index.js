import express from 'express';
import cors from 'cors';
import multer from 'multer';
import path from 'path';
import fs from 'fs';
import { fileURLToPath } from 'url';
import {
  PROGRAM_DIR,
  WORKSPACE_DIR,
  spawnOqm,
  getSystemHealth,
  getPatchCatalog,
  inspectVideo,
  verifyVideo
} from './oqm_bridge.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
const PORT = process.env.PORT || 9090;

// Restrict CORS to localhost only — this is a local-only tool.
app.use(cors({
  origin: (origin, cb) => {
    // Allow requests with no origin (Electron, curl, direct browser navigation)
    // and any localhost / 127.0.0.1 origin.
    if (!origin || /^https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(origin)) {
      cb(null, true);
    } else {
      cb(new Error('CORS: origin not allowed'));
    }
  }
}));
app.use(express.json());

// ---------------------------------------------------------------------------
// Security helpers
// ---------------------------------------------------------------------------

/** Resolve a workspace-relative filename to an absolute path and confirm it
 *  stays inside WORKSPACE_DIR.  Returns null if the path escapes. */
function safeWorkspacePath(filename) {
  if (!filename || typeof filename !== 'string') return null;
  // Strip any leading slashes / backslashes so path.join can't escape
  const stripped = filename.replace(/^[/\\]+/, '');
  if (!stripped) return null;
  const resolved = path.resolve(path.join(WORKSPACE_DIR, stripped));
  // normalise both sides the same way so comparison works on Windows and Linux
  const wsNorm = path.resolve(WORKSPACE_DIR);
  // Must be equal to workspace root OR be a child of it
  if (resolved !== wsNorm && !resolved.startsWith(wsNorm + path.sep)) {
    return null;
  }
  return resolved;
}

/** Allowed video / media MIME types for upload */
const ALLOWED_MIME_TYPES = new Set([
  'video/mp4', 'video/quicktime', 'video/x-msvideo', 'video/x-matroska',
  'video/webm', 'video/mpeg', 'video/3gpp', 'video/3gpp2',
  'video/x-flv', 'video/x-ms-wmv', 'video/ogg', 'video/ts',
]);
/** Allowed patch profile IDs */
const ALLOWED_PROFILES = new Set(['minimal', 'reference', 'structure', 'none']);
/** Allowed individual patch IDs */
const ALLOWED_PATCH_IDS = new Set([
  'faststart', 'strip-free', 'zero-times', 'mvhd-unknown-duration',
  'video-elst-plus-one', 'decoy-audio', 'clean-metadata', 'trailing-pad'
]);

// ---------------------------------------------------------------------------
// Multer — file upload configuration
// ---------------------------------------------------------------------------
const storage = multer.diskStorage({
  destination: (req, file, cb) => {
    cb(null, WORKSPACE_DIR);
  },
  filename: (req, file, cb) => {
    // Sanitize filename (allow only safe chars) and avoid silent overwrite by
    // prepending a millisecond timestamp when the name already exists.
    const safeName = file.originalname.replace(/[^a-zA-Z0-9._-]/g, '_') || 'upload.mp4';
    const dest = path.join(WORKSPACE_DIR, safeName);
    if (fs.existsSync(dest)) {
      const ext = path.extname(safeName);
      const stem = path.basename(safeName, ext);
      cb(null, `${stem}_${Date.now()}${ext}`);
    } else {
      cb(null, safeName);
    }
  }
});

const upload = multer({
  storage,
  // Hard cap: 4 GB.  Prevents disk-fill DoS.
  limits: { fileSize: 4 * 1024 * 1024 * 1024 },
  fileFilter: (req, file, cb) => {
    if (ALLOWED_MIME_TYPES.has(file.mimetype)) {
      cb(null, true);
    } else {
      cb(new Error(`File type not allowed: ${file.mimetype}`));
    }
  }
});

// Active SSE client connections for real-time logs
const sseClients = new Set();

function broadcastLog(logData) {
  const payload = `data: ${JSON.stringify(logData)}\n\n`;
  for (const client of sseClients) {
    try { client.write(payload); } catch (_) { /* client already closed */ }
  }
}

// SSE Log Stream endpoint
app.get('/api/logs/stream', (req, res) => {
  res.writeHead(200, {
    'Content-Type': 'text/event-stream',
    'Cache-Control': 'no-cache',
    'Connection': 'keep-alive'
  });
  res.write(': connected\n\n');
  sseClients.add(res);

  req.on('close', () => {
    sseClients.delete(res);
  });
});

// System Health & Diagnostics
app.get('/api/health', async (req, res) => {
  try {
    const health = await getSystemHealth();
    res.json({ ok: true, ...health });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Catalog of Patches & Profiles
app.get('/api/patches', async (req, res) => {
  try {
    const patches = await getPatchCatalog();
    res.json({ ok: true, ...patches });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Workspace File Explorer
app.get('/api/workspace', (req, res) => {
  try {
    const files = fs.readdirSync(WORKSPACE_DIR)
      .map(file => {
        const fullPath = path.join(WORKSPACE_DIR, file);
        const stat = fs.statSync(fullPath);
        return {
          name: file,
          size: stat.size,
          sizeFormatted: (stat.size / (1024 * 1024)).toFixed(2) + ' MB',
          createdAt: stat.birthtime,
          modifiedAt: stat.mtime,
          isPatched: file.includes('_C.mp4') || file.includes('_B.mp4') || file.includes('_oqm.mp4'),
          isMaster: file.includes('_master.mp4')
        };
      })
      .sort((a, b) => b.modifiedAt - a.modifiedAt);

    res.json({ ok: true, files, workspace: WORKSPACE_DIR });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Upload video file — streams progress via SSE while receiving, so large
// files don't appear to "freeze" the UI.
app.post('/api/upload', (req, res) => {
  // Track bytes received so we can broadcast progress events over SSE.
  const contentLength = parseInt(req.headers['content-length'] || '0', 10);
  let received = 0;
  let lastPct = -1;

  req.on('data', (chunk) => {
    received += chunk.length;
    if (contentLength > 0) {
      const pct = Math.floor((received / contentLength) * 100);
      if (pct !== lastPct) {
        lastPct = pct;
        broadcastLog({ type: 'upload_progress', pct, received, total: contentLength });
      }
    }
  });

  upload.single('video')(req, res, (err) => {
    if (err) {
      if (err.code === 'LIMIT_FILE_SIZE') {
        return res.status(413).json({ ok: false, error: 'File too large (max 4 GB)' });
      }
      return res.status(400).json({ ok: false, error: err.message });
    }
    if (!req.file) {
      return res.status(400).json({ ok: false, error: 'No video file provided' });
    }
    broadcastLog({ type: 'info', text: `Uploaded: ${req.file.filename} (${(req.file.size / 1024 / 1024).toFixed(2)} MB)` });
    res.json({
      ok: true,
      file: {
        name: req.file.filename,
        size: req.file.size,
        path: path.join(WORKSPACE_DIR, req.file.filename)
      }
    });
  });
});

// One-Click / Custom Patch Action
app.post('/api/patch', async (req, res) => {
  const { input, profile = 'minimal', enable = [], disable = [], outputName } = req.body;
  if (!input) {
    return res.status(400).json({ ok: false, error: 'Input file is required' });
  }

  // Validate profile against allowlist
  if (!ALLOWED_PROFILES.has(profile)) {
    return res.status(400).json({ ok: false, error: `Invalid profile: ${profile}` });
  }

  // Validate patch IDs against allowlist
  const enableArr = Array.isArray(enable) ? enable : [];
  const disableArr = Array.isArray(disable) ? disable : [];
  const badEnable = enableArr.filter(p => !ALLOWED_PATCH_IDS.has(p));
  const badDisable = disableArr.filter(p => !ALLOWED_PATCH_IDS.has(p));
  if (badEnable.length || badDisable.length) {
    return res.status(400).json({ ok: false, error: `Unknown patch id(s): ${[...badEnable, ...badDisable].join(', ')}` });
  }

  // Workspace boundary check
  const inputPath = safeWorkspacePath(input);
  if (!inputPath) {
    return res.status(400).json({ ok: false, error: 'Invalid input path' });
  }
  if (!fs.existsSync(inputPath)) {
    return res.status(404).json({ ok: false, error: 'Input file not found in workspace' });
  }

  const tag = profile === 'minimal' ? 'C' : profile === 'reference' ? 'B' : profile === 'structure' ? 'D' : 'patched';
  const rawOutName = outputName
    ? path.basename(outputName).replace(/[^a-zA-Z0-9._-]/g, '_')
    : `${path.parse(path.basename(input)).name}_${tag}.mp4`;
  const outputPath = safeWorkspacePath(rawOutName);
  if (!outputPath) {
    return res.status(400).json({ ok: false, error: 'Invalid output name' });
  }

  const args = ['patch', inputPath, '--profile', profile, '-o', outputPath];
  for (const p of enableArr) args.push('--enable', p);
  for (const p of disableArr) args.push('--disable', p);

  broadcastLog({ type: 'start', text: `Starting Patching Job [${profile.toUpperCase()}] for ${path.basename(input)} -> ${rawOutName}` });

  try {
    const result = await spawnOqm(args, broadcastLog);
    let verifyReport = null;
    if (result.success && fs.existsSync(outputPath)) {
      verifyReport = await verifyVideo(inputPath, outputPath, broadcastLog);
    }

    res.json({
      ok: result.success,
      outputFile: rawOutName,
      verifyReport,
      raw: result.stdout,
      error: result.stderr
    });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Master Transcode Export Action
app.post('/api/export', async (req, res) => {
  const { input, codec = 'h264', crf = 17, kbps, fps, fit, outputName } = req.body;
  if (!input) {
    return res.status(400).json({ ok: false, error: 'Input file is required' });
  }

  if (!['h264', 'h265'].includes(codec)) {
    return res.status(400).json({ ok: false, error: 'Invalid codec' });
  }

  const inputPath = safeWorkspacePath(input);
  if (!inputPath) return res.status(400).json({ ok: false, error: 'Invalid input path' });
  if (!fs.existsSync(inputPath)) {
    return res.status(404).json({ ok: false, error: 'Input file not found in workspace' });
  }

  const rawOutName = outputName
    ? path.basename(outputName).replace(/[^a-zA-Z0-9._-]/g, '_')
    : `${path.parse(path.basename(input)).name}_master.mp4`;
  const outputPath = safeWorkspacePath(rawOutName);
  if (!outputPath) return res.status(400).json({ ok: false, error: 'Invalid output name' });

  const args = ['export', inputPath, outputPath, '--codec', codec];
  if (kbps) {
    args.push('--kbps', String(parseInt(kbps, 10)));
  } else {
    args.push('--crf', String(parseInt(crf, 10)));
  }
  if (fps) args.push('--fps', String(parseFloat(fps)));
  if (fit && /^\d+x\d+$/i.test(String(fit))) args.push('--fit', String(fit));

  broadcastLog({ type: 'start', text: `Starting Master Transcode [${codec.toUpperCase()}] for ${path.basename(input)}` });

  try {
    const result = await spawnOqm(args, broadcastLog);
    res.json({
      ok: result.success,
      outputFile: rawOutName,
      raw: result.stdout,
      error: result.stderr
    });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Inspect MP4 Atoms & Streams
app.post('/api/inspect', async (req, res) => {
  const { filename } = req.body;
  if (!filename) return res.status(400).json({ ok: false, error: 'Filename is required' });

  const targetPath = safeWorkspacePath(filename);
  if (!targetPath) return res.status(400).json({ ok: false, error: 'Invalid filename' });
  if (!fs.existsSync(targetPath)) return res.status(404).json({ ok: false, error: 'File not found' });

  try {
    const info = await inspectVideo(targetPath);
    res.json({ ok: true, filename: path.basename(filename), ...info });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Verify Comparison
app.post('/api/verify', async (req, res) => {
  const { original, patched } = req.body;
  if (!original || !patched) {
    return res.status(400).json({ ok: false, error: 'Both original and patched are required' });
  }

  const origPath = safeWorkspacePath(original);
  const patchPath = safeWorkspacePath(patched);
  if (!origPath || !patchPath) return res.status(400).json({ ok: false, error: 'Invalid file path' });

  try {
    const report = await verifyVideo(origPath, patchPath, broadcastLog);
    res.json({ ok: true, report });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Generate Synthetic Calibration Test Card
app.post('/api/testcard', async (req, res) => {
  const { seconds = 2, fps = 30 } = req.body;
  // filename must be sanitized — never use it raw from user input
  const safeFilename = 'testcard_calib.mp4';
  const outputPath = safeWorkspacePath(safeFilename);

  broadcastLog({ type: 'start', text: `Generating synthetic test card (${seconds}s @ ${fps}fps)` });

  try {
    const result = await spawnOqm(
      ['testcard', outputPath, '--seconds', String(parseInt(seconds, 10)), '--fps', String(parseInt(fps, 10))],
      broadcastLog
    );
    res.json({ ok: result.success, outputFile: safeFilename, raw: result.stdout });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Delete workspace file
app.delete('/api/files/:filename', (req, res) => {
  const targetPath = safeWorkspacePath(req.params.filename);
  if (!targetPath) return res.status(400).json({ ok: false, error: 'Invalid filename' });
  if (!fs.existsSync(targetPath)) return res.status(404).json({ ok: false, error: 'File not found' });

  try {
    fs.unlinkSync(targetPath);
    broadcastLog({ type: 'info', text: `Deleted file: ${path.basename(targetPath)}` });
    res.json({ ok: true });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

// Stream / Download video file with HTTP 206 Partial Content Range support
app.get('/api/files/stream/:filename', (req, res) => {
  const targetPath = safeWorkspacePath(req.params.filename);
  if (!targetPath) return res.status(400).send('Invalid filename');
  if (!fs.existsSync(targetPath)) return res.status(404).send('Not found');

  const stat = fs.statSync(targetPath);
  const fileSize = stat.size;
  const range = req.headers.range;

  if (range) {
    const parts = range.replace(/bytes=/, "").split("-");
    const start = parseInt(parts[0], 10);
    const end = parts[1] ? parseInt(parts[1], 10) : fileSize - 1;
    if (start >= fileSize || end >= fileSize || start > end) {
      return res.status(416).send('Range Not Satisfiable');
    }
    const chunksize = (end - start) + 1;
    const file = fs.createReadStream(targetPath, { start, end });
    res.writeHead(206, {
      'Content-Range': `bytes ${start}-${end}/${fileSize}`,
      'Accept-Ranges': 'bytes',
      'Content-Length': chunksize,
      'Content-Type': 'video/mp4',
    });
    file.pipe(res);
  } else {
    res.writeHead(200, {
      'Content-Length': fileSize,
      'Content-Type': 'video/mp4',
    });
    fs.createReadStream(targetPath).pipe(res);
  }
});

// Direct Download endpoint
app.get('/api/files/download/:filename', (req, res) => {
  const targetPath = safeWorkspacePath(req.params.filename);
  if (!targetPath) return res.status(400).send('Invalid filename');
  if (!fs.existsSync(targetPath)) return res.status(404).send('Not found');
  res.download(targetPath, path.basename(targetPath));
});

// Serve frontend build if exists
const clientDist = path.resolve(__dirname, '../client/dist');
if (fs.existsSync(clientDist)) {
  app.use(express.static(clientDist));
  app.get('*', (req, res) => {
    res.sendFile(path.join(clientDist, 'index.html'));
  });
}

app.listen(PORT, () => {
  console.log(`\n======================================================`);
  console.log(`[*] OQM Nexus Engine - Safe Bridge API Server`);
  console.log(`   Running on: http://localhost:${PORT}`);
  console.log(`   Program Core: ${PROGRAM_DIR}`);
  console.log(`   Active Workspace: ${WORKSPACE_DIR}`);
  console.log(`======================================================\n`);
});
