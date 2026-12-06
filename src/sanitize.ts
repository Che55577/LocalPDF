/**
 * Explicit, one-shot PDF attachment/metadata cleanup. Not a redaction operation
 * or comprehensive PDF sanitization. Keep the input and output separate.
 */
import { loadMuPdf } from "./mupdf";
import type { PDFDocument, PDFObject } from "mupdf";

export interface CleanupOptions {
  attachments: boolean;
  metadata: boolean;
}
export interface CleanupResult {
  bytes: Uint8Array;
  removed: { attachmentAnnotations: number; attachmentReferences: number; metadataReferences: number };
}

const MAX_NODES = 250_000;
function present(o: PDFObject | null | undefined): o is PDFObject {
  return !!o && !o.isNull();
}

function walk(root: PDFObject, visit: (dict: PDFObject) => void): void {
  // Indirect identity avoids page-tree, annotation and outline cycles.
  // A work limit is deliberate: abort instead of returning a partially cleaned PDF.
  const seen = new Set<number>();
  const pending = [root];
  let count = 0;
  while (pending.length) {
    const ref = pending.pop()!;
    if (++count > MAX_NODES) throw new Error("PDF cleanup object limit exceeded");
    if (!present(ref)) continue;
    let obj = ref;
    if (ref.isIndirect()) {
      const n = ref.asIndirect();
      if (seen.has(n)) continue;
      seen.add(n);
      obj = ref.resolve();
    }
    if (!present(obj)) continue;
    if (obj.isDictionary()) visit(obj);
    else if (!obj.isArray()) continue;
    obj.forEach((child) => {
      if (present(child) && (child.isIndirect() || child.isDictionary() || child.isArray())) {
        pending.push(child);
        if (pending.length + count > MAX_NODES) throw new Error("PDF cleanup object limit exceeded");
      }
    });
  }
}

/**
 * Explicit opt-in options; rejects a no-op. Named embedded files, page file
 * attachment annotations, standard associated file and embedded-file references;
 * trailer Info and standard Metadata streams. Does not remove arbitrary private
 * data, visible page content, comments, forms, JavaScript, external links, or
 * metadata in opaque embedded formats. Rewrites invalidate digital signatures.
 * A reachable typed target stream after cleanup is an error, not a partial success.
 */
export async function sanitizePdf(input: Uint8Array, options: CleanupOptions): Promise<CleanupResult> {
  if (!options.attachments && !options.metadata) throw new Error("Select at least one cleanup option");
  // A page annotation mutation can change the active PDF trailer. In the real
  // WASM regression (run 47646416833), deleting Info in that same editing pass
  // left the original Info dictionary in the serialized file, despite reporting
  // its removal. Commit the attachment changes to a private full rewrite, then
  // reopen a fresh document for metadata cleanup. No intermediate bytes are
  // returned to the caller; failure of either stage aborts the entire operation.
  if (options.attachments && options.metadata) {
    const attachments = await sanitizeOnce(input, { attachments: true, metadata: false });
    const metadata = await sanitizeOnce(attachments.bytes, { attachments: false, metadata: true });
    await validateOutput(metadata.bytes, options);
    return {
      bytes: metadata.bytes,
      removed: {
        attachmentAnnotations: attachments.removed.attachmentAnnotations,
        attachmentReferences: attachments.removed.attachmentReferences,
        metadataReferences: metadata.removed.metadataReferences,
      },
    };
  }
  return sanitizeOnce(input, options);
}

async function validateOutput(bytes: Uint8Array, options: CleanupOptions): Promise<void> {
  const mupdf = await loadMuPdf();
  const opened = mupdf.Document.openDocument(Uint8Array.from(bytes), "application/pdf");
  try {
    if (!opened.isPDF() || opened.needsPassword()) throw new Error("Cannot verify cleaned PDF");
    const doc = opened as PDFDocument;
    const trailer = doc.getTrailer();
    if (options.metadata && present(trailer.get("Info"))) throw new Error("Cleaned PDF still has an Info dictionary");
    if (options.attachments) {
      const names = trailer.get("Root", "Names");
      if (present(names) && present(names.get("EmbeddedFiles"))) throw new Error("Cleaned PDF still has embedded files");
      for (let i = 0; i < doc.countPages(); i++) {
        const page = doc.loadPage(i);
        try {
          if (page.getAnnotations().some(annot => annot.getType() === "FileAttachment")) {
            throw new Error("Cleaned PDF still has a file attachment annotation");
          }
        } finally { page.destroy(); }
      }
    }
    walk(trailer, dict => {
      const type = dict.get("Type");
      const name = present(type) && type.isName() ? type.asName() : "";
      if ((options.metadata && (present(dict.get("Metadata")) || name === "Metadata")) ||
          (options.attachments && (present(dict.get("AF")) || present(dict.get("EF")) ||
            present(dict.get("RF")) || name === "EmbeddedFile"))) {
        throw new Error("Cleaned PDF still has a selected attachment or metadata reference");
      }
    });
  } finally {
    opened.destroy();
  }
}

async function sanitizeOnce(input: Uint8Array, options: CleanupOptions): Promise<CleanupResult> {
  if (!options.attachments && !options.metadata) throw new Error("Select at least one cleanup option");
  const mupdf = await loadMuPdf();
  const opened = mupdf.Document.openDocument(Uint8Array.from(input), "application/pdf");
  try {
    if (!opened.isPDF() || opened.needsPassword() || !opened.hasPermission("edit")) {
      throw new Error("PDF cleanup requires an accessible editable PDF");
    }
    const doc = opened as PDFDocument;
    let trailer = doc.getTrailer();
    const removed = { attachmentAnnotations: 0, attachmentReferences: 0, metadataReferences: 0 };
    function remove(dict: PDFObject, key: string, kind: "attachmentReferences" | "metadataReferences") {
      if (present(dict.get(key))) {
        dict.delete(key);
        removed[kind]++;
      }
    }
    if (options.attachments) {
      const names = trailer.get("Root", "Names");
      if (present(names) && names.isDictionary()) remove(names, "EmbeddedFiles", "attachmentReferences");
      for (let i = 0; i < doc.countPages(); i++) {
        const page = doc.loadPage(i);
        try {
          for (const annot of page.getAnnotations()) {
            if (annot.getType() === "FileAttachment") {
              page.deleteAnnotation(annot);
              removed.attachmentAnnotations++;
            }
          }
        } finally {
          page.destroy();
        }
      }
    }
    // Reacquire the active trailer after page edits, not a cached pre-edit handle.
    trailer = doc.getTrailer();
    if (options.metadata) remove(trailer, "Info", "metadataReferences");
    walk(trailer, dict => {
      if (options.metadata) remove(dict, "Metadata", "metadataReferences");
      if (options.attachments) {
        remove(dict, "AF", "attachmentReferences");
        // A file specification can omit /Type. /EF identifies embedded payloads.
        remove(dict, "EF", "attachmentReferences");
        remove(dict, "RF", "attachmentReferences");
      }
    });
    // Reject nonstandard surviving references to typed embedded/metadata streams.
    walk(trailer, dict => {
      const type = dict.get("Type");
      const name = present(type) && type.isName() ? type.asName() : "";
      if ((options.attachments && name === "EmbeddedFile") ||
          (options.metadata && name === "Metadata")) {
        throw new Error("Unsupported surviving embedded-file/metadata reference; no output written");
      }
    });
    const buffer = doc.saveToBuffer("compress,garbage=deduplicate");
    try {
      const bytes = Uint8Array.from(buffer.asUint8Array());
      await validateOutput(bytes, options);
      return { bytes, removed };
    } finally {
      buffer.destroy();
    }
  } finally {
    opened.destroy();
  }
}
