# Registro de mudanças

## [0.4.0](https://github.com/vini84200/avaliador/compare/v0.3.0...v0.4.0) (2026-08-25)

### Features

* **admin:** reformula o painel e a tela de auditoria ([dc85dd6](https://github.com/vini84200/avaliador/commit/dc85dd6584ac0c59cefcfafeb49b92111e85ac54))
* **auditoria:** ancora a cadeia automaticamente, sem intervenção humana ([6de66a2](https://github.com/vini84200/avaliador/commit/6de66a211ad3fef165037aa867b7d5c6e0c639ca))
* **auditoria:** registra a que texto de termo cada avaliador consentiu ([d763687](https://github.com/vini84200/avaliador/commit/d7636879d9cc85195df23439fd928e8eee1e198e))
* **release:** add comments submission option in release configuration ([26abe3c](https://github.com/vini84200/avaliador/commit/26abe3c08425c7e26cca7328c6d327368fff4a8d))

### Bug Fixes

* **amostragem:** sessão de calibração ficava sem fila alguma ([1bc0c8d](https://github.com/vini84200/avaliador/commit/1bc0c8deed305d23dbe79ca5f62642fa08600d01))
* **auditoria:** corrige condição de corrida em registrar() que derrubava a chamada ([0bbfc5c](https://github.com/vini84200/avaliador/commit/0bbfc5c8ee9b8bc72cebf08e0577946df12a87d7))
* **auditoria:** sorteio por linha de comando não selava a semente ([a1c767d](https://github.com/vini84200/avaliador/commit/a1c767dd7c2799a5f23b6146f4527cb619036f73))
* **exemplos:** gera o CSV com fim de linha LF ([9fc16bd](https://github.com/vini84200/avaliador/commit/9fc16bde79461e215034f39a68ffb418d185f4a5))

## [0.3.0](https://github.com/vini84200/avaliador/compare/v0.2.0...v0.3.0) (2026-08-25)

### Features

* **analise:** desfecho primário, aviso de comparações, pausa e fadiga por metade ([9b1705f](https://github.com/vini84200/avaliador/commit/9b1705f6b918595907ae183e6e0015ce168559af))
* **auditoria:** ancoragem externa da cadeia por carimbo de tempo ([7899bfa](https://github.com/vini84200/avaliador/commit/7899bfaf7f554a11a9637bef5bfc601c971a2d0a))
* **auditoria:** cadeia de hashes e compromisso sobre a semente do sorteio ([e75aa3d](https://github.com/vini84200/avaliador/commit/e75aa3d2e0c2a3ccaccbe33bd2685d46d4401480))
* **auditoria:** registra a versão do código em cada evento ([440b5f7](https://github.com/vini84200/avaliador/commit/440b5f772165a8e809f0d1aa23408ec364cf9982))
* **auditoria:** registra as decisões do estudo e revela a semente no desbloqueio ([0fb5d3c](https://github.com/vini84200/avaliador/commit/0fb5d3c143e88f0f54ed949c7f7b2f50b4c7b100))
* **auditoria:** regras automáticas, tela de inspeção e relatório para LLM ([73141df](https://github.com/vini84200/avaliador/commit/73141dfed91c2ae0da40d3e68917c85832b12ae3))

### Bug Fixes

* **amostragem:** torna o sorteio determinado apenas pela semente ([35b45b5](https://github.com/vini84200/avaliador/commit/35b45b505a9b4cdc97b42d84259ac32eb59a9dbd))

## 0.2.0 (2026-08-25)

### Features

* **admin:** ciclo de vida da pesquisa pelos botões do painel ([836530e](https://github.com/vini84200/avaliador/commit/836530e3210eb9b4223ebbc8cbc4d4f8068ed613))
* **admin:** sessão guiada de curadoria de itens-ouro ([63bc0ae](https://github.com/vini84200/avaliador/commit/63bc0aef4a23924af31d86de6595e939e573ac9b))
* **assistente:** assistente guiado de criação de pesquisas ([a34f880](https://github.com/vini84200/avaliador/commit/a34f880e28a6a51301533d0304dfbc556ef2eebe))
* **avaliacoes:** registro de protocolo, consentimento e checagem de cegamento ([13cdfdd](https://github.com/vini84200/avaliador/commit/13cdfdda1384278a22c0a88d8a22fa3f82c4f32f))
* plataforma de validação por especialistas ([f95dbd8](https://github.com/vini84200/avaliador/commit/f95dbd83d944a35443543c596b5a07aa4c5a8c9d))
* **ui:** tema unificado com o admin, claro e escuro ([7d93e52](https://github.com/vini84200/avaliador/commit/7d93e525760a50aa1a5d2882994eac88b5cfa984))
