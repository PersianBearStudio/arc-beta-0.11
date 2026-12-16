/** A compact unified-diff renderer for the approval card and edit results. */
export function DiffView({ diff, maxLines = 40 }: { diff: string; maxLines?: number }) {
  const lines = diff.split("\n").filter((line) => line.length > 0);
  const shown = lines.slice(0, maxLines);
  const hidden = lines.length - shown.length;

  return (
    <div className="diff">
      {shown.map((line, index) => {
        let cls = "diff-line";
        if (line.startsWith("+++") || line.startsWith("---")) cls += " meta";
        else if (line.startsWith("@@")) cls += " hunk";
        else if (line.startsWith("+")) cls += " add";
        else if (line.startsWith("-")) cls += " del";
        return (
          <div key={index} className={cls}>
            {line || " "}
          </div>
        );
      })}
      {hidden > 0 && <div className="diff-line more">… {hidden} more line(s)</div>}
    </div>
  );
}
