---
title: Escanear segredos antes de instalar as dependências e dar nome próprio à stack de produção
author: Rogeriolima
date: 2026-12-16
branch: master
cost: { minutes: 12, tokens: 44394 }
id: l-ed374604
scope: repo
status: active
src: agent
touches:
  - ".github/workflows/container-image.yml"
  - ".dockerignore"
  - ".env.example"
  - AGENTS.md
  - Dockerfile
  - Makefile
  - README.md
---

## Decided
O scanner do CI roda antes da instalação das dependências, because com os pacotes instalados na pasta ele acusa exemplos da documentação do SDK anthropic como contas de serviço do Google. O lock já cobre as vulnerabilidades das dependências.
Uma instância de produção no mesmo servidor do desenvolvimento usa nome de projeto Compose próprio, because o nome padrão vem da pasta e coincidiria: um `down` no desenvolvimento derrubaria a produção.

## Tried and ruled out
Validar o scan localmente só sobre o lock: ruled out because passou aqui e reprovou no CI; é preciso repetir a mesma ordem de passos, com a pasta de pacotes presente.

## Watch out
O build da imagem só acontece se o scan passar: um falso positivo impede a publicação sem afetar a produção.

In the code: passo "Scan libraries with Trivy" antes de "Set up uv" em .github/workflows/container-image.yml; `name: financeiro-prod` no docker-compose.yml da instância.
