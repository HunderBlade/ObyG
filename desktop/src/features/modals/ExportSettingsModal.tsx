import { useMemo, useState } from "react";
import { FileOutput, X } from "lucide-react";
import type { AppConfig, BilingualExportMode, BilingualLineItem } from "../../api/types";

interface Props {
  config: AppConfig;
  sampleItems: BilingualLineItem[];
  currentPageName?: string;
  onClose: () => void;
  onSave: (patch: Partial<AppConfig>) => Promise<void>;
}

const MODE_OPTIONS: { value: BilingualExportMode; label: string; desc: string }[] = [
  {
    value: "all",
    label: "Cả 3 file",
    desc: "_jap.txt + _vi.txt + _bilingual.txt (so le)",
  },
  {
    value: "interleaved",
    label: "Chỉ file so le",
    desc: "Chỉ xuất _bilingual.txt",
  },
  {
    value: "separate",
    label: "2 file tách",
    desc: "Chỉ _jap.txt + _vi.txt như cũ",
  },
];

const FALLBACK_SAMPLE: BilingualLineItem[] = [
  {
    id: 1,
    text: "まあちょっと男前だとは思うけど",
    ruby_text: "まあちょっと男前《おとこまえ》だとは思うけど",
    vi_text: "Ừ thì thấy cũng nam tính đấy",
  },
  { id: 2, text: "おじさんは？", vi_text: "Còn ông chú thì sao?" },
];

export function ExportSettingsModal({
  config,
  sampleItems,
  currentPageName,
  onClose,
  onSave,
}: Props) {
  const [mode, setMode] = useState<BilingualExportMode>(config.bilingual_export_mode || "all");
  const [jpPrefix, setJpPrefix] = useState<string>(config.export_jp_prefix ?? "// ");
  const [viPrefix, setViPrefix] = useState<string>(config.export_vi_prefix ?? "");
  const [pairSep, setPairSep] = useState<string>(config.export_pair_separator ?? "blank");
  const [includeNumbers, setIncludeNumbers] = useState<boolean>(
    Boolean(config.export_include_line_numbers)
  );
  const [exportFurigana, setExportFurigana] = useState<boolean>(
    Boolean(config.export_furigana)
  );
  const [saving, setSaving] = useState(false);

  const previewText = useMemo(() => {
    const source = sampleItems.some((it) => it.text?.trim() || it.vi_text?.trim())
      ? sampleItems.slice(0, 3)
      : FALLBACK_SAMPLE;
    const pairs: string[] = [];
    let num = 0;
    for (const item of source) {
      const jp = ((exportFurigana ? item.ruby_text || item.text : item.text) || "").trim();
      const vi = (item.vi_text || "").trim() || "(Bản dịch tiếng Việt...)";
      if (!jp && !vi) continue;
      num += 1;
      const numPrefix = includeNumbers ? `${num}. ` : "";
      const lines: string[] = [];
      if (jp) lines.push(`${numPrefix}${jpPrefix}${jp}`);
      if (vi) lines.push(`${!jp ? numPrefix : ""}${viPrefix}${vi}`);
      pairs.push(lines.join("\n"));
    }
    const joiner =
      pairSep === "none" || pairSep === ""
        ? "\n"
        : pairSep === "blank"
        ? "\n\n"
        : `\n${pairSep}\n`;
    const header = `/${currentPageName || "001.png"}`;
    return pairs.length ? `${header}\n${pairs.join(joiner)}` : header;
  }, [sampleItems, currentPageName, jpPrefix, viPrefix, pairSep, includeNumbers, exportFurigana]);

  const handleSave = async () => {
    setSaving(true);
    try {
      await onSave({
        bilingual_export_mode: mode,
        export_jp_prefix: jpPrefix,
        export_vi_prefix: viPrefix,
        export_pair_separator: pairSep,
        export_include_line_numbers: includeNumbers,
        export_furigana: exportFurigana,
      });
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/55 flex items-center justify-center p-4">
      <div
        className="w-full max-w-lg rounded-xl border shadow-2xl flex flex-col max-h-[88vh]"
        style={{ background: "var(--bg-panel)", borderColor: "var(--border)" }}
      >
        <div
          className="px-4 py-3 border-b flex items-center justify-between"
          style={{ borderColor: "var(--border)" }}
        >
          <div className="flex items-center gap-2 font-semibold text-sm">
            <FileOutput className="w-4 h-4" style={{ color: "var(--accent)" }} />
            <span>Cài đặt xuất file &amp; Typeset so le</span>
          </div>
          <button type="button" onClick={onClose} className="p-1 rounded hover:opacity-75 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3.5 overflow-y-auto text-xs">
          <div>
            <label className="block font-medium mb-1.5">Kiểu xuất khi chương có bản dịch</label>
            <div className="grid grid-cols-3 gap-2">
              {MODE_OPTIONS.map((opt) => (
                <button
                  key={opt.value}
                  type="button"
                  onClick={() => setMode(opt.value)}
                  className="p-2 rounded-lg border text-left cursor-pointer"
                  style={{
                    borderColor: mode === opt.value ? "var(--accent)" : "var(--border)",
                    background: mode === opt.value ? "var(--row-selected)" : "var(--bg-input)",
                  }}
                >
                  <div className="font-semibold">{opt.label}</div>
                  <div className="text-[10px] mt-0.5" style={{ color: "var(--text-muted)" }}>
                    {opt.desc}
                  </div>
                </button>
              ))}
            </div>
          </div>

          <div className={mode === "separate" ? "opacity-50 space-y-3" : "space-y-3"}>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="font-medium">Ký hiệu dòng Nhật</label>
                  <div className="flex gap-1 text-[10px]">
                    {["// ", "[JP] ", ""].map((preset) => (
                      <button
                        key={preset || "empty"}
                        type="button"
                        onClick={() => setJpPrefix(preset)}
                        className="px-1.5 py-0.5 rounded border cursor-pointer"
                        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                      >
                        {preset || "Trống"}
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="text"
                  value={jpPrefix}
                  onChange={(e) => setJpPrefix(e.target.value)}
                  placeholder="Ví dụ: // "
                  className="w-full px-2.5 py-1.5 rounded-lg border outline-none selectable font-mono"
                  style={{
                    background: "var(--bg-input)",
                    borderColor: "var(--border)",
                    color: "var(--text-main)",
                  }}
                />
              </div>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="font-medium">Ký hiệu dòng Việt</label>
                  <div className="flex gap-1 text-[10px]">
                    {["", "-> ", "[VI] "].map((preset) => (
                      <button
                        key={preset || "empty"}
                        type="button"
                        onClick={() => setViPrefix(preset)}
                        className="px-1.5 py-0.5 rounded border cursor-pointer"
                        style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
                      >
                        {preset || "Trống"}
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="text"
                  value={viPrefix}
                  onChange={(e) => setViPrefix(e.target.value)}
                  placeholder="(trống)"
                  className="w-full px-2.5 py-1.5 rounded-lg border outline-none selectable font-mono"
                  style={{
                    background: "var(--bg-input)",
                    borderColor: "var(--border)",
                    color: "var(--text-main)",
                  }}
                />
              </div>
            </div>

            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="font-medium">Ngăn cách giữa các cặp thoại</label>
                <div className="flex gap-1 text-[10px]">
                  {[
                    { v: "blank", label: "Dòng trống" },
                    { v: "none", label: "Không" },
                    { v: "---", label: "---" },
                    { v: "===", label: "===" },
                  ].map((opt) => (
                    <button
                      key={opt.v}
                      type="button"
                      onClick={() => setPairSep(opt.v)}
                      className="px-1.5 py-0.5 rounded border cursor-pointer"
                      style={{
                        borderColor: pairSep === opt.v ? "var(--accent)" : "var(--border)",
                        background: pairSep === opt.v ? "var(--row-selected)" : "var(--bg-input)",
                      }}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>
              <input
                type="text"
                value={pairSep}
                onChange={(e) => setPairSep(e.target.value)}
                placeholder="blank, none, hoặc ký hiệu tự nhập (vd: ---)"
                className="w-full px-2.5 py-1.5 rounded-lg border outline-none selectable font-mono"
                style={{
                  background: "var(--bg-input)",
                  borderColor: "var(--border)",
                  color: "var(--text-main)",
                }}
              />
            </div>

            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={includeNumbers}
                onChange={(e) => setIncludeNumbers(e.target.checked)}
              />
              <span>Đánh số thứ tự bong bóng (1., 2., ...)</span>
            </label>
          </div>

          <label
            className="flex items-start gap-2 p-2.5 rounded-lg border cursor-pointer select-none"
            style={{ borderColor: "var(--border)", background: "var(--bg-input)" }}
          >
            <input
              type="checkbox"
              className="mt-0.5"
              checked={exportFurigana}
              onChange={(e) => setExportFurigana(e.target.checked)}
            />
            <div>
              <div className="font-medium">Xuất kèm Furigana (漢字《かんじ》)</div>
              <div className="text-[11px] mt-0.5" style={{ color: "var(--text-muted)" }}>
                Áp dụng cho file tiếng Nhật (.txt, _jap.txt) và dòng Nhật trong _bilingual.txt. Chương đã lưu vẫn giữ nguyên furigana.
              </div>
            </div>
          </label>

          <div>
            <div className="font-medium mb-1" style={{ color: "var(--text-muted)" }}>
              Xem trước file so le (_bilingual.txt)
            </div>
            <pre
              className="p-2.5 rounded-lg border font-mono text-[11px] leading-5 overflow-x-auto max-h-40 whitespace-pre-wrap selectable"
              style={{
                background: "var(--bg-input)",
                borderColor: "var(--border)",
                color: "var(--text-main)",
              }}
            >
              {previewText}
            </pre>
          </div>
        </div>

        <div
          className="px-4 py-3 border-t flex justify-end gap-2"
          style={{ borderColor: "var(--border)" }}
        >
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded-lg border text-xs cursor-pointer"
            style={{ borderColor: "var(--border)" }}
          >
            Hủy
          </button>
          <button
            type="button"
            disabled={saving}
            onClick={handleSave}
            className="px-4 py-1.5 rounded-lg text-xs font-semibold cursor-pointer disabled:opacity-50"
            style={{ background: "var(--accent)", color: "var(--on-accent)" }}
          >
            {saving ? "Đang lưu..." : "Lưu cài đặt"}
          </button>
        </div>
      </div>
    </div>
  );
}
