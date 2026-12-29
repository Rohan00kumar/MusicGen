/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#070B14',
        surface: '#0E1525',
        panel: '#131C30',
        borderdim: '#1E2A45',
        gold: '#E5B454',
        cyanaccent: '#38BDF8',
      },
      fontFamily: {
        sans: ['Inter', 'Segoe UI', 'system-ui', 'sans-serif'],
      },
    },
  },
  plugins: [],
}
