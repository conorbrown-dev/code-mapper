import Link from 'next/link'

export default function HomePage() {
  return (
    <main>
      <h1>Shop</h1>
      <Link href="/reports/7">A report</Link>
      <Link href="/about">About us</Link>
    </main>
  )
}
