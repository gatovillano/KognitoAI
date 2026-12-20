import { NextResponse } from 'next/server';
import fs from 'fs';
import path from 'path';
import { Readable } from 'stream';

export const dynamic = 'force-dynamic';

const APK_FILENAME = 'kogniboard.apk';

function resolveApkPath(): string | null {
  const candidates = [
    process.env.KOGNIBOARD_APK_PATH,
    // Ruta real del proyecto kognito-boardroom (flutter android build)
    path.resolve(process.cwd(), '../kognito-boardroom/android/build/app/outputs/flutter-apk/app-release.apk'),
    // Ruta alternativa mencionada / variantes comunes
    path.resolve(process.cwd(), '../kognito-boardroom/build/app/outputs/flutter-apk/app-release.apk'),
    path.resolve(process.cwd(), '../kognito-boardroom/android/build/app/outputs/apk/release/app-release.apk'),
    // Dentro del propio repo (por si se copia a public/downloads)
    path.resolve(process.cwd(), 'public/downloads/kogniboard.apk'),
  ].filter(Boolean) as string[];

  for (const candidate of candidates) {
    try {
      if (candidate && fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
        return candidate;
      }
    } catch {
      // ignorar y probar siguiente
    }
  }
  return null;
}

function buildHeaders(filePath: string, size: number) {
  return {
    'Content-Type': 'application/vnd.android.package-archive',
    'Content-Length': String(size),
    'Content-Disposition': `attachment; filename="${APK_FILENAME}"`,
    'Cache-Control': 'no-store',
    // Permite que el navegador/gestor de descargas retome si se corta
    'Accept-Ranges': 'bytes',
    'X-Apk-Source': path.basename(path.dirname(filePath)),
  };
}

export async function HEAD() {
  const filePath = resolveApkPath();
  if (!filePath) {
    return new NextResponse(null, { status: 404 });
  }
  const stat = fs.statSync(filePath);
  return new NextResponse(null, { status: 200, headers: buildHeaders(filePath, stat.size) });
}

export async function GET(request: Request) {
  const filePath = resolveApkPath();
  if (!filePath) {
    return NextResponse.json(
      {
        error: 'APK no encontrada',
        detail:
          'No se localizó el archivo APK. Configura KOGNIBOARD_APK_PATH o compila la app en Proyectos/kognito-boardroom.',
      },
      { status: 404 }
    );
  }

  const stat = fs.statSync(filePath);
  const size = stat.size;
  const range = request.headers.get('range');

  if (range) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(range);
    if (match) {
      const start = match[1] ? parseInt(match[1], 10) : 0;
      const end = match[2] ? parseInt(match[2], 10) : size - 1;
      if (start >= size || end >= size || start > end) {
        return new NextResponse(null, {
          status: 416,
          headers: { 'Content-Range': `bytes */${size}` },
        });
      }
      const chunkSize = end - start + 1;
      const nodeStream = fs.createReadStream(filePath, { start, end });
      const webStream = Readable.toWeb(nodeStream) as unknown as ReadableStream;
      return new NextResponse(webStream, {
        status: 206,
        headers: {
          ...buildHeaders(filePath, size),
          'Content-Length': String(chunkSize),
          'Content-Range': `bytes ${start}-${end}/${size}`,
        },
      });
    }
  }

  const nodeStream = fs.createReadStream(filePath);
  const webStream = Readable.toWeb(nodeStream) as unknown as ReadableStream;
  return new NextResponse(webStream, {
    status: 200,
    headers: buildHeaders(filePath, size),
  });
}
