const scale = v => Math.round(v / 2)

export default function ReportChart({ points }) {
  return (
    <svg className="chart" width="300" height="100">
      {points.map((p, i) => <circle key={i} cx={i * 10} cy={100 - scale(p)} r="2" />)}
    </svg>
  )
}
