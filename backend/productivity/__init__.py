"""
Produtividade (FEATURE_PRODUCTIVITY): tarefas, lembretes, habitos, timers,
historico da area de transferencia, rotinas e gravacao de tela.

Dados em data/v6.db (features.storage). O agendador e um laco asyncio
proprio: o projeto nao tinha scheduler, e um tique de 1 s para timers e
lembretes nao justifica uma dependencia nova.
"""
