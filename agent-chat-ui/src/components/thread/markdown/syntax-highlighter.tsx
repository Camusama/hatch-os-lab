import { PrismAsyncLight as SyntaxHighlighterPrism } from "react-syntax-highlighter";
import tsx from "react-syntax-highlighter/dist/esm/languages/prism/tsx";
import python from "react-syntax-highlighter/dist/esm/languages/prism/python";
import { coldarkDark, coldarkCold } from "react-syntax-highlighter/dist/cjs/styles/prism";
import { FC, useEffect, useState } from "react";

// Register languages you want to support
SyntaxHighlighterPrism.registerLanguage("js", tsx);
SyntaxHighlighterPrism.registerLanguage("jsx", tsx);
SyntaxHighlighterPrism.registerLanguage("ts", tsx);
SyntaxHighlighterPrism.registerLanguage("tsx", tsx);
SyntaxHighlighterPrism.registerLanguage("python", python);

interface SyntaxHighlighterProps {
  children: string;
  language: string;
  className?: string;
}

/** 跟随 <html class="dark">：深色用 coldarkDark，浅色用 coldarkCold。 */
function useIsDark() {
  const [dark, setDark] = useState(true);
  useEffect(() => {
    const el = document.documentElement;
    const read = () => setDark(el.classList.contains("dark"));
    read();
    const mo = new MutationObserver(read);
    mo.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => mo.disconnect();
  }, []);
  return dark;
}

export const SyntaxHighlighter: FC<SyntaxHighlighterProps> = ({
  children,
  language,
  className,
}) => {
  const dark = useIsDark();
  return (
    <SyntaxHighlighterPrism
      language={language}
      style={dark ? coldarkDark : coldarkCold}
      customStyle={{
        margin: 0,
        width: "100%",
        background: "transparent",
        padding: "0.25rem 1rem 0.9rem",
        fontSize: "13px",
        lineHeight: "20px",
        overflowX: "auto",
      }}
      codeTagProps={{ style: { fontFamily: "var(--font-mono)", background: "transparent" } }}
      className={className}
    >
      {children}
    </SyntaxHighlighterPrism>
  );
};
