# IT 10 — Manutenção Corretiva e Preventiva
**Revisão:** 22 | **Data:** 2026-06-11 | **Aprovação:** Diretor de Produção

---

## 1 — OBJETIVO

Estabelecer a sistemática para execução, registro e controle das manutenções corretivas e preventivas, garantindo a disponibilidade dos equipamentos e evitando a parada no fornecimento de produtos ao cliente.

A partir da Revisão 22, os registros, controles e acompanhamentos passam a ser gerenciados exclusivamente pelo **Sistema de Gestão de Manutenção (SGM)**, acessado em rede interna.

---

## 2 — EXECUTANTE

Funcionários pré-estabelecidos, devidamente cadastrados no SGM com papel de **executor**, ou serviço terceirizado autorizado.

---

## 3 — DESCRIÇÃO

### 3.1 — Cadastro de Máquinas e Equipamentos

Todos os equipamentos são cadastrados no módulo **Equipamentos** do SGM. Cada equipamento recebe:

- Código único (TAG)
- Nome, fabricante, modelo, número de série
- Fábrica e setor de instalação
- Tipo de manutenção (corretiva / preventiva / ambas)
- Indicação se controla horímetro

O **setor de contabilidade** informa mensalmente ao SGQ, pelo relatório "Bens Adquiridos", quais equipamentos foram adquiridos. O SGQ, junto ao Diretor de Produção, decide quais devem ser cadastrados no sistema e qual o tipo de manutenção aplicável.

#### Responsabilidades do SGQ ao cadastrar novo equipamento:

1. Cadastrar o equipamento no módulo **Equipamentos** do SGM
2. Fixar a identificação física (plaqueta/numeração) no equipamento
3. Verificar com o Diretor de Produção a necessidade de Plano de Manutenção Preventiva
4. Se necessário, criar o plano no módulo **Preventiva** do SGM
5. Solicitar ao RH o registro de treinamento dos executores do plano (instrutor e treinando)
6. O plano somente será ativado no sistema após o início efetivo de operação do equipamento

---

### 3.2 — Manutenção Corretiva

Sempre que ocorrer falha ou problema em um equipamento:

1. O **operador/funcionário** deve desligar o equipamento e comunicar imediatamente ao seu líder imediato
2. O líder ou SGQ abre uma **Ordem de Serviço (OS)** do tipo **Corretiva** no SGM, informando:
   - Equipamento
   - Descrição do problema
   - Prioridade (baixa / normal / alta / urgente)
   - Prazo estimado
3. A prioridade de atendimento é definida pelo **Gerente de Produção**
4. O executor designado registra a execução na OS: descrição do serviço realizado, custo e fotos (evidências)
5. O **líder do setor** valida a execução no SGM (aprova ou reprova com justificativa)
6. OS validadas são consideradas concluídas; OS reprovadas retornam ao executor para retrabalho

> Equipamentos que podem ser substituídos por outro durante o processo poderão ter apenas manutenção corretiva, conforme decisão do Diretor de Produção.

---

### 3.3 — Manutenção Preventiva

A manutenção preventiva é aplicada aos equipamentos considerados indispensáveis ao processo fabril ou cujas falhas podem gerar prejuízo (ex.: laser, robô, viradeira, CNC, linha de pintura).

#### 3.3.1 — Plano de Manutenção Preventiva

Cada equipamento com manutenção preventiva possui um ou mais **Planos Preventivos** cadastrados no SGM, contendo:

- Nome e descrição do plano
- Tipo de gatilho: **por tempo** (dias) ou **por horímetro** (horas de operação) ou **duplo** (o que vencer primeiro)
- Intervalo definido
- Executor(es) designados
- Checklist de itens a verificar/executar
- Indicação se a manutenção é **interna** ou **terceirizada** (com nome do fornecedor)
- Número de revisão do plano

#### 3.3.2 — Execução da Manutenção Preventiva

1. O SGM calcula automaticamente a **próxima data de execução** (ou horímetro) com base no intervalo configurado
2. Quando a preventiva está próxima de vencer ou já vencida, o módulo **"A Vencer"** exibe o alerta
3. O SGQ ou líder gera a **Ordem de Serviço preventiva** no SGM (individualmente ou em lote)
4. O executor acessa a OS, preenche o **checklist** do plano, registra:
   - Hora de início e fim
   - Descrição do serviço realizado
   - Fotos de evidência (antes e depois)
   - Nome da empresa executante (se terceirizado)
5. O **líder do setor** valida a execução: aprova ou reprova com motivo
6. Após validação, o SGM atualiza automaticamente a data/horímetro da última execução e calcula a próxima

#### 3.3.3 — Prazo de Realização

A manutenção preventiva pode ser realizada **até o último dia do mês** em que vence o prazo planejado.

> **Exemplo:** Plano com vencimento em 05/10 pode ser executado até 31/10 sem ser considerado atraso.

#### 3.3.4 — Manutenções por Horímetro

- O **operador** ou responsável registra periodicamente a leitura do horímetro no módulo **Horímetro** do SGM
- O sistema emite alerta quando a diferença entre a leitura atual e a próxima execução é ≤ 15% do intervalo programado
- O processo de geração de OS e validação segue o mesmo fluxo da manutenção por tempo

#### 3.3.5 — Manutenções Realizadas por Terceiros

- O agendamento deve ser solicitado com **no mínimo 60 dias de antecedência**
- O SGQ solicita o agendamento ao **setor de Aquisição** por e-mail, conforme descrito no Plano de Manutenção Preventiva do equipamento
- Após a realização, o **relatório técnico original** do terceiro deve ser:
  - Encaminhado ao SGQ para arquivamento (módulo **Documentos** do SGM e/ou pasta física)
  - Uma cópia arquivada junto à pasta física do equipamento
- Quando o relatório for recebido diretamente por e-mail pelo setor de Aquisição, este deve encaminhar cópia ao SGQ e ao líder do setor
- Na OS do SGM, o campo **empresa executante** deve ser preenchido

#### 3.3.6 — Responsabilidades

| Cargo | Autoridade / Responsabilidade |
|---|---|
| Diretor Executivo, Diretor de Produção, Diretor de Engenharia | Autoridade para alterar datas de manutenção preventiva, desde que com justificativa e análise de risco documentada |
| Líderes de Produção | Garantir que os planos de manutenção preventiva do setor sejam executados dentro do prazo; validar execuções no SGM; encaminhar relatórios técnicos de terceiros ao SGQ; solicitar postergação ao SGQ quando necessário, com autorização do Diretor de Produção |
| SGQ | Criar e revisar planos no SGM; solicitar agendamento de manutenções terceirizadas ao setor de Aquisição; arquivar relatórios de terceiros; monitorar execuções via dashboard do SGM; informar ao RH necessidade de treinamento |
| Setor de Aquisição | Agendar manutenções terceirizadas; encaminhar cópias de relatórios técnicos ao SGQ e ao líder do setor |
| Executores | Realizar manutenções dentro do prazo; registrar execuções no SGM com checklist, fotos e descrição |

---

### 3.4 — Postergação de Manutenção Preventiva

Quando não for possível executar a manutenção preventiva no prazo estabelecido:

1. O **líder do setor** solicita a postergação no SGM (módulo **Postergações**), informando o motivo
2. A solicitação requer **autorização do Diretor de Produção**, registrada no próprio sistema
3. O SGQ aprova ou rejeita a solicitação no SGM; se aprovado, define o novo prazo
4. Enquanto houver postergação ativa, a OS não é contabilizada como atraso no dashboard
5. O líder **não deve validar** o Acompanhamento Mensal de Manutenção Preventiva enquanto houver preventiva pendente sem postergação aprovada
6. A análise de risco na mudança de periodicidade deve levar em conta o histórico de manutenções corretivas do equipamento

---

### 3.5 — Lubrificação

A lubrificação das máquinas é responsabilidade do **operador** do equipamento, realizada sempre que necessário, conforme as atribuições de sua função.

---

## 4 — ACOMPANHAMENTO E CONTROLE

### 4.1 — Painel do Líder (SGM)

O SGM disponibiliza a cada líder um **Painel** com:

- KPIs do setor: total de OS, abertas, concluídas, atrasadas, aguardando validação
- Preventivas aguardando validação
- Chamados (OS corretivas) aguardando validação
- Chamados em aberto/andamento
- Preventivas a vencer nos próximos 30 dias
- Preventivas atrasadas com status de postergação

### 4.2 — Dashboard do SGQ / Admin (SGM)

O SGQ acompanha através do **Dashboard** do SGM:

- Total de OS no período (filtros: mês, trimestre, semestre, ano; fábrica; setor)
- OS por tipo (preventiva vs. corretiva), por status, por setor
- MTTR (tempo médio de reparo)
- % de cumprimento preventivo
- Custo total das manutenções
- Gráfico de Pareto dos 10 equipamentos com mais OS
- Evolução de custo por mês

### 4.3 — Acompanhamento de Postergações

O SGQ acompanha todas as solicitações de postergação pelo módulo específico do SGM, incluindo histórico de aprovações e rejeições.

---

## 5 — CHECKLIST DE ATIVIDADES POR RESPONSABILIDADE

### 5.1 — Acompanhamento Mensal das Manutenções (SGQ)

- [ ] Verificar no dashboard do SGM as manutenções concluídas e pendentes no mês
- [ ] Se houver postergação solicitada, verificar se há registro de autorização do Diretor de Produção no sistema
- [ ] Checar se todas as execuções validadas possuem checklist preenchido e fotos anexadas na OS
- [ ] Verificar OS com status "executada" pendentes de validação de líder

### 5.2 — Acompanhamento de Manutenções Externas (SGQ)

- [ ] Antecipar com o setor de Aquisição o agendamento de terceirizadas com ≥ 60 dias de antecedência
- [ ] Após execução: arquivar relatório/laudo original no módulo **Documentos** do SGM e providenciar cópia física para a pasta do equipamento
- [ ] Analisar recomendações dos laudos com o Diretor de Produção e abrir OS de acompanhamento se aplicável
- [ ] Incluir número do relatório/laudo na OS e, se for por horímetro, no registro de leitura do SGM

### 5.3 — Máquinas Adquiridas (SGQ)

- [ ] Cadastrar o equipamento no módulo **Equipamentos** do SGM
- [ ] Fixar identificação física no equipamento (plaqueta/TAG)
- [ ] Verificar com o Diretor de Produção a necessidade de Plano de Manutenção Preventiva
- [ ] Se necessário: criar plano no SGM, definir executores e checklist
- [ ] Solicitar ao RH registro de treinamento dos executores (instrutor e treinando)
- [ ] Ativar o plano no SGM somente após início de operação do equipamento

### 5.4 — Revisão de Planos de Manutenção (SGQ)

- [ ] Desativar o plano anterior no SGM (o sistema mantém histórico de revisões)
- [ ] Criar nova revisão do plano com as alterações solicitadas (campo "revisão" do plano)
- [ ] Registrar o motivo da revisão no SGM
- [ ] Solicitar ao RH registro de treinamento sobre o plano revisado
- [ ] Se necessário, atualizar o tipo de manutenção no cadastro do equipamento

### 5.5 — Máquinas Sucateadas (SGQ)

- [ ] Inativar o equipamento no módulo **Equipamentos** do SGM
- [ ] Desativar os planos preventivos vinculados ao equipamento
- [ ] Comunicar ao setor de Contabilidade o sucateamento, através do documento "Sucateamento de Máquinas e Equipamentos"

### 5.6 — Máquinas Sucateadas (Produção)

- [ ] Comunicar ao SGQ o sucateamento do equipamento através do formulário **"Sucateamento de Máquinas e Equipamentos"**, com justificativa e assinatura do Diretor de Produção

---

## 6 — CRITÉRIOS DO SISTEMA (SGM)

| Critério | Regra |
|---|---|
| Prazo de execução | Pode ser realizada até o último dia do mês em que vence o prazo (ex.: vencimento 05/10 → válido até 31/10) |
| Alerta de horímetro | Gerado quando faltam ≤ 15% do intervalo para próxima execução |
| Numeração de OS | Formato automático: OS-AAAA-XXXX |
| Assinatura de execução | Substituída pelo login do executor no SGM (rastreável por auditoria) |
| Arquivamento | Trilha de auditoria completa em todas as ações do sistema |
| Acesso por papel | Admin, Líder, Manutenção, Operador — cada papel vê apenas o escopo de sua responsabilidade |

---

## 7 — DOCUMENTOS DE APOIO

- Módulo **Dashboard** do SGM — indicadores e gráficos
- Módulo **Preventiva / A Vencer** do SGM — alertas de vencimento
- Módulo **Painel do Líder** do SGM — acompanhamento por setor
- Módulo **Postergações** do SGM — workflow de adiamento
- Módulo **Horímetro** do SGM — controle por horas de operação
- Módulo **Documentos** do SGM — manuais, certificados e relatórios técnicos
- Formulário físico: **Sucateamento de Máquinas e Equipamentos**
- Relatórios técnicos de terceiros (originais: SGQ; cópia: pasta do equipamento)

---

## 8 — REGISTROS DA QUALIDADE

| Identificação | Proteção / Responsável | Recuperação | Local de Armazenamento | Tempo de Retenção | Disposição |
|---|---|---|---|---|---|
| Ordens de Serviço (OS) | SGQ / SGM | Por número, equipamento, período | SGM (banco de dados) | Indefinido (sistema) | Inativação lógica |
| Execuções de Preventiva | SGQ / SGM | Por plano, executor, período | SGM (banco de dados) | Indefinido (sistema) | Inativação lógica |
| Fotos e evidências de OS | SGQ / SGM | Por OS | SGM (servidor de arquivos) | 5 anos | Exclusão após prazo |
| Relatórios técnicos de terceiros | SGQ | Por equipamento | SGM (Documentos) + pasta física | 5 anos | Arquivo morto |
| Formulário Sucateamento | SGQ | Por equipamento | Pasta SGQ | 5 anos | Arquivo morto |
| Planos de Manutenção Preventiva | SGQ / SGM | Por equipamento | SGM (banco de dados) | Indefinido (histórico de revisões) | Inativação lógica |

---

## 9 — O QUE PRECISA SER IMPLEMENTADO NO SISTEMA

> Esta seção é de uso interno do SGQ/TI e lista os itens do procedimento que ainda não possuem suporte completo no SGM.

### Prioridade Alta

| # | Item do Procedimento | Situação no Sistema | Implementação Necessária |
|---|---|---|---|
| 1 | **Agendamento de terceirizadas com 60 dias de antecedência** | Sistema tem flag de manutenção externa e fornecedor, mas sem alerta automático de prazo de agendamento | Criar alerta automático no módulo Preventiva: quando plano é terceirizado e faltam ≤ 60 dias para vencimento, exibir aviso de que agendamento deve ser providenciado |
| 2 | **Número do relatório técnico de terceiro vinculado à OS** | OS tem campo empresa executante, mas não campo de número do relatório | Adicionar campo "Nº Relatório Técnico" na OS e na execução de preventiva para manutenções externas |
| 3 | **Verificação de treinamento do executor antes de assinar OS** | Sistema tem cadastro de colaboradores mas sem vínculo com Matriz de Versatilidade/treinamentos | Implementar módulo de Treinamentos: vincular colaboradores a equipamentos/planos com data de treinamento; validar ao executar OS se executor tem treinamento vigente |

### Prioridade Média

| # | Item do Procedimento | Situação no Sistema | Implementação Necessária |
|---|---|---|---|
| 4 | **Notificação ao setor de Aquisição para agendar terceirizadas** | Processo manual (e-mail) fora do sistema | Criar funcionalidade de emissão de solicitação de compra/agendamento para manutenções terceirizadas, gerada pelo SGQ e enviada ao setor de Aquisição pelo sistema |
| 5 | **Formulário "Sucateamento de Máquinas e Equipamentos"** | Processo manual externo | Criar formulário digital de sucateamento no sistema, com campo de justificativa e aprovação do Diretor de Produção, que ao aprovar inativa automaticamente o equipamento e seus planos |
| 6 | **Notificação à Contabilidade no sucateamento** | Não existe no sistema | Ao aprovar sucateamento, gerar notificação ou relatório para o setor de Contabilidade |
| 7 | **Análise de risco na alteração de periodicidade** | Postergação existe, mas sem campo de análise de risco formal | Adicionar campo "Análise de Risco" no fluxo de postergação aprovada pelo Diretor, com histórico de corretivas do equipamento como embasamento |

### Prioridade Baixa

| # | Item do Procedimento | Situação no Sistema | Implementação Necessária |
|---|---|---|---|
| 8 | **Integração com relatório "Bens Adquiridos" da Contabilidade** | Não existe no sistema | Criar módulo de integração ou importação do relatório mensal de novos bens, gerando notificação ao SGQ para análise e cadastro |
| 9 | **Registro de horímetro no relatório técnico de terceiro** | Campo de leitura de horímetro existe, mas não vinculado ao relatório técnico | Ao registrar execução de preventiva por horímetro com terceiro, pré-preencher automaticamente a leitura do horímetro no campo de observações da OS |

---

## 10 — HISTÓRICO DE MODIFICAÇÕES

| Data | Rev. | Descrição | Elaboração | Revisão | Aprovação |
|---|---|---|---|---|---|
| 10/10/2022 | 17 | Alterado item 3.3 tabela de cargos; incluído item 5 (Checklist) | Andreia Dressler | Andreia Dressler | Paulo Fernando Alves |
| 19/12/2022 | 18 | Excluído indicador de parada de máquina do item 5.1 | Vanderléia Ferreira | Andreia Dressler | Paulo Fernando Alves |
| 18/07/2023 | 19 | Acrescentado: orientação sobre assinatura do Acompanhamento Mensal com manutenção pendente | Igor Mallmann | Igor Mallmann | Paulo Fernando Alves |
| 05/06/2024 | 20 | Incluído item 5.5 (comunicar Contabilidade sobre sucateamento); incluído item 5.6 (responsabilidade da Produção no sucateamento); atualizado Diagrama de Processo | Vanderléia Bolsin | Igor Mallmann | Paulo Fernando Alves |
| 02/08/2024 | 21 | Incluída observação no item 5.3: plano somente disposto na máquina após início de operação | Vanderléia Bolsin | Igor Mallmann | Paulo Fernando Alves |
| 11/06/2026 | 22 | Procedimento reescrito para aderência ao Sistema de Gestão de Manutenção (SGM). Substituição dos controles em papel/Excel pelo SGM. Adicionada Seção 9 com gaps de implementação do sistema. | SGQ | — | — |
