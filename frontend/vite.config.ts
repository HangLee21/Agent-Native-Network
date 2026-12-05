import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({ plugins:[vue()], resolve:{ alias:{ '@':fileURLToPath(new URL('./src',import.meta.url)) } }, build:{ rollupOptions:{ input:{ studio:fileURLToPath(new URL('./studio.html',import.meta.url)), index:fileURLToPath(new URL('./index.html',import.meta.url)) } } } })
