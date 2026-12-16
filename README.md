# EcoView - Sistema de Visualização de Dados em Tempo Real

![Django](https://img.shields.io/badge/Django-092E20?style=for-the-badge&logo=django&logoColor=white)
![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Bootstrap](https://img.shields.io/badge/Bootstrap-563D7C?style=for-the-badge&logo=bootstrap&logoColor=white)

Sistema completo para coleta, armazenamento e visualização de dados em tempo real de sistemas desenvolvidos pelo Grupo de Pesquisas em Modelagem HidroAmbiental e Ecotecnologias da UFSM.

## Sumário
- [Funcionalidades](#funcionalidades)
- [Tecnologias Utilizadas](#️-tecnologias-utilizadas)
- [Como Usar](#como-usar)
- [Autenticação RFID](#autenticacao-rfid)
- [Arquitetura de Software](#arquitetura-de-software)
- [Contribuição](#contribuição)
- [Licença](#licença)
- [Contato](#contato)

## Funcionalidades

- Coleta de dados em tempo real via API REST
- Dashboard interativo com gráficos dinâmicos (Chart.js)
- Gerenciamento de dados com tabelas paginadas e filtros
- Suporte a múltiplos sensores e dispositivos
- Exportação de dados (CSV, JSON, Excel)
- Atualização de firmware OTA (Over the Air)
- **Autenticação de acesso via cartão RFID**

## 🛠️ Tecnologias Utilizadas

| Componente | Tecnologias                                                         |
|------------|---------------------------------------------------------------------|
| Backend    | Python 3.9+, Django 4.2, Django REST Framework, SQLite              |
| Firmware   | C++ (Arduino Core), ESP32/ESP8266                                   |
| Frontend   | HTML5, Bootstrap 5, Chart.js (para gráficos de histórico)           |
| Sensores   | DS18B20, DHT-11, UV, Anemômetro                                    |
| RFID       | Leitor RFID + ESP8266                                               |

## Como Usar

- Acesse o sistema pelo navegador (endereço do servidor).
- Cadastre-se e aguarde autorização do administrador.
- Após login, acesse o dashboard para visualizar dados em tempo real.
- Exporte dados conforme necessário.

## Autenticação RFID

O sistema permite cadastrar cartões RFID e controlar o acesso físico via ESP8266:
- Cadastre os cartões RFID pelo painel de administração.
- A ESP8266 envia o UID do cartão via POST para `/api/verifica_cartao/`.
- O backend responde se o cartão está autorizado (`{"autorizado": true}` ou `false`).
- A ESP8266 pode então liberar ou negar o acesso conforme a resposta.

### Registro de ponto por RFID

Além do controle de acesso, o projeto agora registra ponto automaticamente quando o ESP8266 envia o UID para:

```text
POST /api/ponto/
```

O backend grava:
- Nome do aluno
- UID do cartão
- Data e hora exatas
- Tipo de batida alternando entre **ENTRADA** e **SAÍDA**

O firmware pronto está em:

```text
hardwares/esp8266_rfid_ponto.ino
```

Antes de compilar, copie `hardwares/esp8266_secrets.example.h` para `hardwares/esp8266_secrets.h` e configure SSID, senha Wi-Fi e, se necessário, a chave `PONTO_API_KEY`. O arquivo com credenciais reais é ignorado pelo Git.

### Como gravar os alunos e associar os UID

Para criar uma conta, entre no EcoView com uma conta administradora e acesse **Meu Cartão**. No formulário **Criar conta e vincular cartão**, informe nome, sobrenome, usuário, categoria, UID, meta semanal e uma senha temporária com pelo menos 12 caracteres. O administrador pode digitar a senha ou gerar uma aleatória no navegador. A senha é armazenada somente como hash; entregue-a ao usuário por um canal privado. No primeiro login, o usuário será obrigado a escolher uma senha pessoal com pelo menos 12 caracteres antes de acessar o sistema. O perfil e o cartão são salvos juntos, e o site impede cadastrar usuário ou UID duplicado.

O cadastro abaixo cria os usuários IC que ainda não existem, adiciona-os ao grupo `ic`, cria/atualiza o perfil e associa cada UID ao usuário. Execute primeiro em simulação e depois no servidor para aplicar:

```bash
python scripts/seed_ic_cards.py --dry-run
python scripts/seed_ic_cards.py
```

Novas contas do script de provisionamento ficam sem senha utilizável; o script preserva as senhas existentes e interrompe se um UID já estiver vinculado a outro usuário. Para novos usuários e senhas temporárias, prefira o formulário administrativo no site.

UID cadastrados no script:

| UID | Nome |
|---|---|
| `0417796A2F6481` | Luize Baldoni |
| `047D4B6A2F6480` | Gabrielle Barcellos |
| `0485EB622F6480` | Lyncoln Jurich |
| `04C6676A2F6480` | Eduarda Schossler |
| `0472EA622F6480` | Amanda Belitz |
| `97F3965F` | Fabiana Pimentel |
| `E7CB925F` | Agatha Duarte |

As metas semanais do cadastro são 10 horas para Eduarda, 16 horas para Agatha e 20 horas para os demais alunos listados.

### Se o servidor disser que o usuário não faz parte de nenhum grupo autorizado

Isso normalmente acontece quando a base de produção tem usuários já criados, mas sem o grupo Django ou sem o `PerfilUsuario` correspondente.

Para corrigir isso no servidor, rode:

```bash
python scripts/sync_authorized_users.py
```

Se quiser apenas conferir o que será ajustado sem salvar nada:

```bash
python scripts/sync_authorized_users.py --dry-run
```

O script:
- cria/ajusta o `PerfilUsuario`
- adiciona o grupo correto (`ic`, `adm`, `professor`)
- tenta preencher a base de usuários já existentes com as permissões esperadas

### Exemplo de integração no ESP8266

O firmware em `hardwares/esp8266_rfid_ponto.ino`:
- lê o UID com o MFRC522
- emite bip com lógica invertida no buzzer
- envia o UID em JSON via `POST` para `/api/ponto/`, incluindo `X-API-KEY` quando configurada
- não chama mais o Google Apps Script

Configure a mesma chave `PONTO_API_KEY` no `.env` do Django e em `ECOVIEW_API_KEY` no firmware antes de gravá-lo. O firmware de ponto usa `https://ecotecview.duckdns.org/api/ponto/` com validação TLS pelo certificado raiz ISRG Root X1. Ele sincroniza o relógio via NTP para validar o período do certificado; a rede precisa permitir DNS e NTP de saída, além de HTTPS. Se o domínio ou a CA do servidor mudar, atualize o firmware e grave-o novamente.

Se o ESP8266 retornar `HTTP -1`, o monitor serial registra o IP resolvido por DNS, heap livre e o erro BearSSL para diferenciar falhas de DNS, memória e handshake TLS. Confira também a sincronização NTP indicada no monitor serial.
Garanta que:
- `ECOVIEW_API_URL` use o domínio que corresponde ao certificado TLS do Nginx
- o Django/Gunicorn esteja escutando na rede (`0.0.0.0` ou via nginx)
- o IP do servidor esteja liberado em `ALLOWED_HOSTS` quando `DEBUG = False`

O endpoint oferece `GET /api/ponto/?ping=1` como healthcheck. Em desenvolvimento, os cookies seguros são desativados quando `DEBUG=True`; em produção permanecem habilitados.

### Migração da planilha e banco de horas

Após aplicar as migrations (`python manage.py migrate`), exporte os CSVs da planilha para uma pasta e execute:

```bash
python manage.py importar_planilha_ponto --dir caminho/para/csvs --dry-run
python manage.py importar_planilha_ponto --dir caminho/para/csvs
python manage.py fechar_entradas_pos_20h
python manage.py fechar_semanas_ponto
```

O importador é idempotente e informa divergências em relação ao `RFID_Banco_de_Horas.csv`; **não desligue o Apps Script até confirmar que o relatório não aponta divergências**. O fechamento semanal usa domingo a sábado e grava snapshots imutáveis.

Para importar diretamente o histórico de batidas do arquivo Excel, use a aba `Registros`:

```bash
python manage.py importar_planilha_ponto --xlsx RFID.xlsx --dry-run
python manage.py importar_planilha_ponto --xlsx RFID.xlsx
```

Essa opção importa apenas as batidas da aba `Registros` e ignora as demais abas. UID conhecidos são associados aos respectivos usuários; registros com UID desconhecido são preservados com cartão sem proprietário, sem atribuí-los a um aluno por suposição. Confira a simulação antes de executar sem `--dry-run`.

Exemplo de requisição ESP8266:
```cpp
HTTPClient http;
http.begin("http://SEU_SERVIDOR/api/verifica_cartao/");
http.addHeader("Content-Type", "application/json");
String payload = "{\"uid\":\"12345678\"}";
int httpResponseCode = http.POST(payload);
String resposta = http.getString();
http.end();
```

## Arquitetura de Software
```mermaid
---
config:
  layout: dagre
---
flowchart TD
    E["**Views.py**"] -- **Show data graphs** --> A["**Frontend: Dashboard Web**"]
    B["**API: Django Backend**"] -- **Validating and processing** --> C["**Models.py**"]
    C -- **Save and recover** --> D[("**SQLite**")]
    D -- **Search and show** --> C
    B -- **Send POST** --> E
    F["**Hardware: ESP32**"] -- **Converted and packed** --> H["**Json File**"]
    H -- **Send data_sensors** --> B
    G["**Sensors**"] -- **Analog or digital Sinal** --> F
     E:::Backend
     E:::Backend
     A:::Frontend
     A:::Frontend
     B:::Backend
     B:::Backend
     C:::Backend
     C:::Backend
     D:::Banco
     D:::Banco
     F:::Hardware
     F:::Hardware
     H:::Aqua
     G:::Hardware
    classDef Backend fill:#f9f,stroke:#333,stroke-width:2px
    classDef Frontend fill:#ccf,stroke:#333,stroke-width:2px
    classDef Banco fill:#cff,stroke:#333,stroke-width:2px
    classDef Hardware fill:#FFE0B2, color:#000000
    classDef Aqua stroke-width:1px, stroke-dasharray:none, stroke:#46EDC8, fill:#DEFFF8, color:#378E7A
    style E color:#000000
    style A color:#000000 
    style B color:#000000
    style C color:#000000
    style D color:#000000
    style F color:#000000
    style H color:#000000
    style G stroke:#000000,color:#000000

```

## Contribuição

1. Faça um fork do repositório
2. Crie uma branch (`git checkout -b feature/nova-feature`)
3. Realize os commits das suas alterações
4. Envie um Pull Request

## Licença

Este projeto está sob a licença MIT.

## Contato

Para dúvidas, sugestões ou colaborações, entre em contato:
- [Seu Nome](mailto:seu.email@exemplo.com)  
- Grupo de Pesquisas em Modelagem HidroAmbiental e Ecotecnologias - UFSM
- [LinkedIn](https://www.linkedin.com/in/seu-perfil)
