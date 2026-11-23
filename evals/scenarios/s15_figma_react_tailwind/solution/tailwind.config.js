/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        primary: '#1E88E5',
        ink: '#2D2A26',
        muted: '#6B6560',
        placeholder: '#F3E5D8',
      },
      fontFamily: {
        sans: ['Inter', 'ui-sans-serif', 'system-ui', 'sans-serif'],
      },
      boxShadow: {
        card: '0px 4px 12px 0px rgba(0, 0, 0, 0.08)',
      },
    },
  },
  plugins: [],
}
