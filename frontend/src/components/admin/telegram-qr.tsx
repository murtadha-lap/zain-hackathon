"use client"

import { Check, Copy, Download, TriangleAlert } from "lucide-react"
import { useId, useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { encode } from "uqr"
import { Button } from "@/components/ui/button"

// Fixed colours, not theme tokens: a QR code has to stay dark on white to scan, also in dark mode.
// Deeper versions of the brand gradient (--primary → --chart-5) so the contrast with white stays high.
const INK_FROM = "oklch(0.46 0.25 293)"
const INK_TO = "oklch(0.5 0.21 262)"
const LOGO_FROM = "oklch(0.541 0.247 293.009)"
const LOGO_TO = "oklch(0.623 0.214 259.815)"
const QUIET = 2 // white margin around the code, in modules
const SPARKLES =
  "M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z"

/** Rounded-rectangle path; with an inner one and fill-rule="evenodd" it draws a ring. */
function roundRect(x: number, y: number, w: number, h: number, r: number) {
  return `M${x + r},${y}h${w - 2 * r}a${r},${r} 0 0 1 ${r},${r}v${h - 2 * r}a${r},${r} 0 0 1 -${r},${r}h-${w - 2 * r}a${r},${r} 0 0 1 -${r},-${r}v-${h - 2 * r}a${r},${r} 0 0 1 ${r},-${r}z`
}

function useQr(text: string) {
  return useMemo(() => {
    // H: up to 30% of the code can be covered (the logo in the middle takes about 6%)
    const qr = encode(text, { ecc: "H", border: 0 })
    const n = qr.size
    let logo = Math.round(n * 0.24)
    if (logo % 2 === 0) logo += 1
    const lo = (n - logo) / 2
    const inLogo = (x: number, y: number) => x >= lo && x < lo + logo && y >= lo && y < lo + logo
    const inEye = (x: number, y: number) => (x < 7 && y < 7) || (x >= n - 7 && y < 7) || (x < 7 && y >= n - 7)
    const dots: [number, number][] = []
    qr.data.forEach((row, y) =>
      row.forEach((on, x) => {
        if (on && !inEye(x, y) && !inLogo(x, y)) dots.push([x, y])
      }),
    )
    const eyes = [
      [0, 0],
      [n - 7, 0],
      [0, n - 7],
    ]
    return { n, dots, eyes, logo, lo }
  }, [text])
}

function QrSvg({ text, svgRef }: { text: string; svgRef: React.Ref<SVGSVGElement> }) {
  const { n, dots, eyes, logo, lo } = useQr(text)
  const id = useId().replace(/[^a-zA-Z0-9]/g, "")
  const full = n + QUIET * 2
  const pad = 0.6 // gap between the code and the logo
  const box = logo - pad * 2
  return (
    <svg
      ref={svgRef}
      xmlns="http://www.w3.org/2000/svg"
      viewBox={`${-QUIET} ${-QUIET} ${full} ${full}`}
      className="block size-full"
      role="img"
      aria-label={`QR code for ${text}`}
    >
      <defs>
        {/* in user space, so it runs across the whole code and not across each dot */}
        <linearGradient id={`${id}-ink`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2={n} y2={n}>
          <stop offset="0" stopColor={INK_FROM} />
          <stop offset="1" stopColor={INK_TO} />
        </linearGradient>
        <linearGradient id={`${id}-logo`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor={LOGO_FROM} />
          <stop offset="1" stopColor={LOGO_TO} />
        </linearGradient>
      </defs>
      <rect x={-QUIET} y={-QUIET} width={full} height={full} rx={QUIET * 1.5} fill="#fff" />
      <g fill={`url(#${id}-ink)`}>
        {/* rounded squares that touch: separate round dots looked nice but some readers failed on them */}
        {dots.map(([x, y]) => (
          <rect key={`${x}-${y}`} x={x} y={y} width={1} height={1} rx={0.4} />
        ))}
        {eyes.map(([x, y]) => (
          <g key={`${x}-${y}`}>
            <path fillRule="evenodd" d={`${roundRect(x, y, 7, 7, 2.2)}${roundRect(x + 1, y + 1, 5, 5, 1.4)}`} />
            <path d={roundRect(x + 2, y + 2, 3, 3, 0.9)} />
          </g>
        ))}
      </g>
      <rect x={lo + pad} y={lo + pad} width={box} height={box} rx={box * 0.3125} fill={`url(#${id}-logo)`} />
      <svg x={lo + pad + box / 4} y={lo + pad + box / 4} width={box / 2} height={box / 2} viewBox="0 0 24 24">
        <g fill="none" stroke="#fafafa" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d={SPARKLES} />
          <path d="M20 2v4" />
          <path d="M22 4h-4" />
          <circle cx="4" cy="20" r="2" />
        </g>
      </svg>
    </svg>
  )
}

async function svgToPng(svg: SVGSVGElement, size: number): Promise<Blob> {
  const xml = new XMLSerializer().serializeToString(svg)
  const url = URL.createObjectURL(new Blob([xml], { type: "image/svg+xml;charset=utf-8" }))
  try {
    const img = new Image()
    img.width = size
    img.height = size
    await new Promise<void>((resolve, reject) => {
      img.onload = () => resolve()
      img.onerror = () => reject(new Error("Couldn't draw the QR code"))
      img.src = url
    })
    const canvas = document.createElement("canvas")
    canvas.width = size
    canvas.height = size
    canvas.getContext("2d")!.drawImage(img, 0, 0, size, size)
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("Couldn't make the PNG"))), "image/png"),
    )
  } finally {
    URL.revokeObjectURL(url)
  }
}

/** QR code that opens the bot's chat in Telegram, with copy and download. */
export function TelegramQr({ username, receiving }: { username: string; receiving: boolean }) {
  const link = `https://t.me/${username}`
  const svgRef = useRef<SVGSVGElement>(null)
  const [copied, setCopied] = useState(false)

  async function copy() {
    try {
      await navigator.clipboard.writeText(link)
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch {
      toast.error("Couldn't copy the link", { description: link })
    }
  }

  async function download() {
    if (!svgRef.current) return
    try {
      const blob = await svgToPng(svgRef.current, 1024)
      const a = document.createElement("a")
      a.href = URL.createObjectURL(blob)
      a.download = `${username}-qr.png`
      a.click()
      URL.revokeObjectURL(a.href)
    } catch (err) {
      toast.error("Couldn't download the QR code", { description: err instanceof Error ? err.message : undefined })
    }
  }

  return (
    <div className="animate-in fade-in zoom-in-95 from-primary/10 via-primary/5 to-chart-5/10 flex flex-col items-center gap-3 rounded-xl border bg-gradient-to-br p-4 duration-300">
      <div className="size-44 rounded-2xl shadow-md ring-1 ring-black/5 transition-transform duration-300 hover:scale-[1.03]">
        <QrSvg text={link} svgRef={svgRef} />
      </div>
      <div className="space-y-0.5 text-center">
        <p className="text-sm font-medium">Scan to chat with the bot</p>
        <p className="text-muted-foreground font-mono text-xs">t.me/{username}</p>
      </div>
      {!receiving ? (
        <p className="text-warning-foreground bg-warning/15 border-warning/40 flex items-start gap-1.5 rounded-md border px-2 py-1.5 text-xs dark:text-warning">
          <TriangleAlert className="mt-px size-3.5 shrink-0" />
          The bot is off: messages won&apos;t become tickets until it is on.
        </p>
      ) : null}
      <div className="flex gap-2">
        <Button type="button" size="sm" variant="outline" onClick={copy}>
          {copied ? <Check className="size-4" /> : <Copy className="size-4" />} {copied ? "Copied" : "Copy link"}
        </Button>
        <Button type="button" size="sm" variant="outline" onClick={download}>
          <Download className="size-4" /> PNG
        </Button>
      </div>
    </div>
  )
}
