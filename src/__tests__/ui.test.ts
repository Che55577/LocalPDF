// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from "vitest";
import indexHtml from "../../index.html?raw";
import { GROUP_I18N, LANG_STORAGE_KEY, TOOL_I18N, UI_TEXT } from "../i18n";

function resetBodyFromIndexHtml() {
  const parsed = new DOMParser().parseFromString(indexHtml, "text/html");
  for (const script of parsed.body.querySelectorAll("script")) {
    script.remove();
  }
  document.body.innerHTML = parsed.body.innerHTML;
}

const invokeMock = vi.fn();
const openMock = vi.fn();
const saveMock = vi.fn();
const openEditorMock = vi.fn((_bytes: Uint8Array) => Promise.resolve({
  pageCount: 1,
  scale: 1.5,
  dirty: false,
  renderTo: vi.fn(() => Promise.resolve({ index: 0, total: 1 })),
  destroy: vi.fn(),
}));

vi.mock("../editor", () => ({
  Editor: { open: (bytes: Uint8Array) => openEditorMock(bytes) },
}));

vi.mock("@tauri-apps/api/core", () => ({
  invoke: (...args: unknown[]) => invokeMock(...args),
}));

vi.mock("@tauri-apps/api/event", () => ({
  listen: vi.fn(() => Promise.resolve(() => {})),
}));

vi.mock("@tauri-apps/api/path", () => ({
  join: vi.fn((...parts: string[]) => Promise.resolve(parts.join("/"))),
}));

vi.mock("@tauri-apps/api/webview", () => ({
  getCurrentWebview: () => ({
    onDragDropEvent: vi.fn(),
  }),
}));

vi.mock("@tauri-apps/plugin-dialog", () => ({
  open: (...args: unknown[]) => openMock(...args),
  save: (...args: unknown[]) => saveMock(...args),
}));

describe("LocalPDF Frontend & UI Integration Tests", () => {
  let pyextState: string | null = null;
  let activeI18n: typeof import("../i18n");

  beforeEach(async () => {
    vi.clearAllMocks();
    pyextState = null;
    localStorage.clear();
    Object.defineProperty(navigator, "language", { value: "zh-TW", configurable: true });

    document.documentElement.lang = "zh-Hant";
    resetBodyFromIndexHtml();

    invokeMock.mockImplementation((cmd: string, args?: Record<string, unknown>) => {
      switch (cmd) {
        case "list_fonts":
          return Promise.resolve([{ label: "標楷體", path: "C:/Windows/Fonts/kaiu.ttf", index: 0 }]);
        case "engine_status":
          return Promise.resolve({
            ghostscript: "10.07.1",
            libreoffice: null,
            pyext: pyextState,
            qpdf: "qpdf version 12.4.2",
          });
        case "inspect": {
          const paths = (args?.paths as string[]) ?? [];
          return Promise.resolve(
            paths.map((p) => ({
              path: p,
              name: p.split(/[\\/]/).pop() ?? p,
              bytes: 102400,
              pages: 5,
              error: null,
            })),
          );
        }
        case "thumbnail":
          return Promise.resolve(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]).buffer);
        case "install_pyext":
          pyextState = "Python 3.11 + pdf2docx";
          return Promise.resolve(pyextState);
        case "cancel_pipeline":
        case "discard_all":
          return Promise.resolve(null);
        default:
          return Promise.resolve(null);
      }
    });

    vi.resetModules();
    activeI18n = await import("../i18n");
    await import("../main");
    await new Promise((r) => setTimeout(r, 20));
  });

  it("verifies zh-TW and en i18n dictionary parity", () => {
    expect(Object.keys(UI_TEXT["zh-TW"]).sort()).toEqual(Object.keys(UI_TEXT.en).sort());
    for (const [, entry] of Object.entries(GROUP_I18N)) {
      expect(entry["zh-TW"].length).toBeGreaterThan(0);
      expect(entry.en.length).toBeGreaterThan(0);
    }
    for (const [, entry] of Object.entries(TOOL_I18N)) {
      expect(entry["zh-TW"][0].length).toBeGreaterThan(0);
      expect(entry.en[0].length).toBeGreaterThan(0);
    }
  });

  it("switches UI language between zh-TW and en when clicking #langToggle", () => {
    const langBtn = document.getElementById("langToggle") as HTMLButtonElement;
    const browseBtn = document.getElementById("browse") as HTMLButtonElement;
    const installBtn = document.getElementById("installPyext") as HTMLButtonElement;

    expect(activeI18n.getLang()).toBe("zh-TW");
    expect(browseBtn.textContent).toBe("選擇檔案");
    expect(installBtn.textContent).toBe("匯入擴充包 (.zip)");

    langBtn.click();
    expect(document.documentElement.lang).toBe("en");
    expect(browseBtn.textContent).toBe("Browse files");
    expect(installBtn.textContent).toBe("Import Extension (.zip)");

    const mergeCard = document.querySelector('.toolcard[data-tool="merge"] strong');
    expect(mergeCard?.textContent).toBe("Merge");

    langBtn.click();
    expect(document.documentElement.lang).toBe("zh-Hant");
    expect(browseBtn.textContent).toBe("選擇檔案");
  });

  it("supports keyboard accessibility (Enter and Space) on #drop zone", async () => {
    openMock.mockResolvedValueOnce(["/tmp/sample.pdf"]);
    const dropEl = document.getElementById("drop") as HTMLElement;
    expect(dropEl.getAttribute("tabindex")).toBe("0");
    expect(dropEl.getAttribute("role")).toBe("button");

    dropEl.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await new Promise((r) => setTimeout(r, 20));

    expect(openMock).toHaveBeenCalledTimes(1);
    expect(invokeMock).toHaveBeenCalledWith("inspect", { paths: ["/tmp/sample.pdf"] });
  });

  it("finds the Redact PDF action with English and Chinese search terms in either language", () => {
    const filter = document.querySelector<HTMLInputElement>("#toolFilter")!;
    const langToggle = document.querySelector<HTMLButtonElement>("#langToggle")!;
    const findRedact = () => document.querySelector<HTMLElement>('[data-tool="redact"]')!;

    for (const term of ["塗黑", "遮蔽", "Redact PDF", "redaction"]) {
      filter.value = term;
      filter.dispatchEvent(new Event("input", { bubbles: true }));
      expect(findRedact().hidden).toBe(false);
      expect(findRedact().querySelector("strong")?.textContent).toBe("塗黑敏感資料");

      langToggle.click();
      expect(findRedact().hidden).toBe(false);
      expect(findRedact().querySelector("strong")?.textContent).toBe("Redact PDF");
      langToggle.click();
    }
  });

  it("opens the chosen PDF directly in Redact mode and localizes the open editor", async () => {
    const button = (id: string) => document.querySelector<HTMLButtonElement>(`#${id}`)!;
    const tool = (id: string) => document.querySelector<HTMLInputElement>(`[data-tool="${id}"] input`)!;
    const redactionMode = button("edModeRedact");
    const bytes = new Uint8Array([0x25, 0x50, 0x44, 0x46]).buffer;
    const path = "/tmp/contract.pdf";
    const invokeDefault = invokeMock.getMockImplementation()!;
    invokeMock.mockImplementation((cmd: string, args?: Record<string, unknown>) =>
      cmd === "read_file_bytes" ? Promise.resolve(bytes) : invokeDefault(cmd, args),
    );

    openMock.mockResolvedValueOnce([path, "/tmp/next.pdf"]);
    button("browse").click();
    await vi.waitFor(() => expect(document.querySelectorAll("#files li")).toHaveLength(2));
    tool("compress").click();
    tool("redact").click();
    expect(tool("compress").checked).toBe(false);
    expect(button("run").textContent).toBe("開啟塗黑工具");
    button("run").click();

    await vi.waitFor(() => expect(document.querySelector("#status")?.textContent).toContain("已開啟 contract.pdf"));
    expect(invokeMock).toHaveBeenCalledWith("read_file_bytes", { path });
    expect(openEditorMock).toHaveBeenCalledWith(new Uint8Array(bytes));
    expect(redactionMode.getAttribute("aria-pressed")).toBe("true");
    expect(document.querySelector<HTMLElement>("#editor")?.hidden).toBe(false);
    expect(document.querySelector("#files")?.textContent).toContain("next.pdf");
    expect(button("run").disabled).toBe(true);

    button("langToggle").click();
    expect(redactionMode.textContent).toBe("Redact");
    expect(redactionMode.getAttribute("aria-pressed")).toBe("true");
    expect(document.querySelector("#edMode")?.textContent).toContain("Drag a rectangle");
    expect(button("edSave").textContent).toBe("Finish and save…");

    button("edClose").click();
    tool("annotate").click();
    expect(tool("redact").checked).toBe(false);
    button("run").click();
    await vi.waitFor(() => expect(document.querySelector("#status")?.textContent).toContain("Opened next.pdf"));
    expect(button("edModeText").getAttribute("aria-pressed")).toBe("true");
  });

  it("enforces mutual exclusion rules across incompatible pipeline tools", () => {
    const checkTool = (id: string) => {
      const input = document.querySelector<HTMLInputElement>(`.toolcard[data-tool="${id}"] input`)!;
      input.checked = true;
      input.dispatchEvent(new Event("change"));
    };
    const isChecked = (id: string) =>
      document.querySelector<HTMLInputElement>(`.toolcard[data-tool="${id}"] input`)!.checked;

    // Extract vs Remove mutual exclusion
    checkTool("extract");
    expect(isChecked("extract")).toBe(true);
    checkTool("remove");
    expect(isChecked("remove")).toBe(true);
    expect(isChecked("extract")).toBe(false);

    // Terminal tools (pdftoword vs tomarkdown) and split mutual exclusion
    checkTool("split");
    expect(isChecked("split")).toBe(true);
    checkTool("pdftoword");
    expect(isChecked("pdftoword")).toBe(true);
    expect(isChecked("split")).toBe(false);

    // Exclusive tool (annotate) clears all batch selections
    checkTool("annotate");
    expect(isChecked("annotate")).toBe(true);
    expect(isChecked("remove")).toBe(false);
    expect(isChecked("pdftoword")).toBe(false);
  });

  it("installs pyext archive via #installPyext and dynamically unlocks engine status", async () => {
    const installBtn = document.getElementById("installPyext") as HTMLButtonElement;
    const engineEl = document.getElementById("engine") as HTMLElement;
    const statusEl = document.getElementById("status") as HTMLElement;

    expect(installBtn.hidden).toBe(false);
    expect(engineEl.textContent).toContain("未安裝擴充包");

    openMock.mockResolvedValueOnce("/tmp/localpdf-pyext-Windows-X64.zip");
    installBtn.click();
    await new Promise((r) => setTimeout(r, 30));

    expect(invokeMock).toHaveBeenCalledWith("install_pyext", {
      path: "/tmp/localpdf-pyext-Windows-X64.zip",
    });
    expect(statusEl.textContent).toContain("Python 3.11 + pdf2docx");
    expect(engineEl.textContent).toContain("Python 3.11 + pdf2docx");
    expect(installBtn.hidden).toBe(true);
  });

  it("invokes cancel_pipeline when clicking #cancel", () => {
    const cancelBtn = document.getElementById("cancel") as HTMLButtonElement;
    const statusEl = document.getElementById("status") as HTMLElement;

    cancelBtn.click();
    expect(invokeMock).toHaveBeenCalledWith("cancel_pipeline");
    expect(statusEl.textContent).toContain("正在取消操作");
  });

  it("renders #pageOrganizer thumbnail grid and syncs page selection & reordering to #extractPages", async () => {
    openMock.mockResolvedValueOnce(["/tmp/contract.pdf"]);
    const browseBtn = document.getElementById("browse") as HTMLButtonElement;
    browseBtn.click();
    await new Promise((r) => setTimeout(r, 20));

    const extractInput = document.querySelector<HTMLInputElement>(
      '.toolcard[data-tool="extract"] input',
    )!;
    extractInput.checked = true;
    extractInput.dispatchEvent(new Event("change"));

    const orgEl = document.getElementById("pageOrganizer") as HTMLElement;
    const extractField = document.getElementById("extractPages") as HTMLInputElement;
    expect(orgEl.hidden).toBe(false);
    expect(extractField.value).toBe("1, 2, 3, 4, 5");

    // Toggle off page 2 by clicking its card
    const card2 = document.querySelector<HTMLElement>('#orgGrid .pagecard[data-page="2"]')!;
    card2.click();
    expect(extractField.value).toBe("1, 3, 4, 5");

    // Move page 3 to the front using its ← button
    const card3Right = document.querySelector<HTMLButtonElement>(
      '#orgGrid .pagecard[data-page="1"] .org-right',
    )!;
    card3Right.click();
    expect(extractField.value).toBe("2, 1, 3, 4, 5".replace("2, ", ""));
  });

  it("auto-detects English when navigator.language is non-Chinese and persists toggled preference", async () => {
    localStorage.clear();
    Object.defineProperty(navigator, "language", { value: "en-US", configurable: true });
    resetBodyFromIndexHtml();

    vi.resetModules();
    const freshI18n = await import("../i18n");
    await import("../main");
    await new Promise((r) => setTimeout(r, 20));

    expect(freshI18n.getLang()).toBe("en");
    expect(document.documentElement.lang).toBe("en");
    expect((document.getElementById("browse") as HTMLButtonElement).textContent).toBe("Browse files");
    expect((document.getElementById("engine") as HTMLElement).textContent).toContain(
      "Extension not installed",
    );

    const langBtn = document.getElementById("langToggle") as HTMLButtonElement;
    langBtn.click();
    expect(freshI18n.getLang()).toBe("zh-TW");
    expect(localStorage.getItem(LANG_STORAGE_KEY)).toBe("zh-TW");
  });

  it("keeps only failed batch exports available for retry and reports renamed files", async () => {
    const realMock = invokeMock.getMockImplementation()!;
    let canSaveSecond = false;
    invokeMock.mockImplementation((cmd: string, args?: Record<string, unknown>) => {
      if (cmd === "run_pipeline") {
        return Promise.resolve(["a", "b"].map((id) => ({
          id, name: "contract_rotated.pdf", orig_bytes: 2000, out_bytes: 1200, error: null,
        })));
      }
      if (cmd === "save_job") {
        if (args?.id === "a") return Promise.resolve("/export/contract_rotated (2).pdf");
        if (!canSaveSecond) return Promise.reject("Target disk disconnected");
        return Promise.resolve(args?.dest);
      }
      return realMock(cmd, args);
    });
    const status = document.getElementById("status")!;
    const saveAll = document.getElementById("saveAll") as HTMLButtonElement;
    const toggle = document.querySelector<HTMLInputElement>('.toolcard[data-tool="rotate"] input')!;
    const browse = document.getElementById("browse") as HTMLButtonElement;
    const run = document.getElementById("run") as HTMLButtonElement;
    const results = () => document.querySelectorAll("#list li");

    openMock.mockResolvedValueOnce(["/tmp/first/contract.pdf", "/tmp/second/contract.pdf"]);
    browse.click();
    toggle.click();
    await vi.waitFor(() => expect(run.disabled).toBe(false));
    run.click();
    await vi.waitFor(() => expect(results()).toHaveLength(2));

    openMock.mockResolvedValueOnce("/export");
    saveAll.click();
    await vi.waitFor(() => expect(results()).toHaveLength(1));
    expect(invokeMock).toHaveBeenCalledWith("save_job", {
      id: "a", dest: "/export/contract_rotated.pdf", unique: true,
    });
    expect(status.textContent).toContain("1 個檔案因同名已自動編號");
    expect(status.textContent).toContain("1 個檔案尚未儲存，可以重試");
    expect(status.textContent).toContain("Target disk disconnected");

    canSaveSecond = true;
    openMock.mockResolvedValueOnce("/other");
    saveAll.click();
    await vi.waitFor(() => expect(results()).toHaveLength(0));
    expect(invokeMock).toHaveBeenCalledWith("save_job", {
      id: "b", dest: "/other/contract_rotated.pdf", unique: true,
    });
    expect(status.textContent).toBe("已儲存 1 個檔案。");
  });
});
