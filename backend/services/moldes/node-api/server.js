import { criarApp } from "./app.js";

const porta = Number(process.env.PORT ?? 3000);
criarApp().listen(porta, () => console.log(`API em http://127.0.0.1:${porta}`));
