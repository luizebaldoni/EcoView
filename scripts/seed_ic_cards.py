"""Cria os usuários IC e associa cada UID RFID ao respectivo aluno.

Uso:
    python scripts/seed_ic_cards.py
    python scripts/seed_ic_cards.py --password 123456
    python scripts/seed_ic_cards.py --dry-run

O script assume que o projeto está no diretório raiz do repositório.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.contrib.auth.models import Group, User  # noqa: E402

from app.models import CartaoRFID, PerfilUsuario  # noqa: E402


@dataclass(frozen=True)
class Aluno:
    first_name: str
    last_name: str
    username: str
    uid: str
    meta_semanal_horas: int = 20


ALUNOS = [
    Aluno("Luize", "Baldoni", "luize", "0417796A2F6481"),
    Aluno("Gabrielle", "Barcellos", "gabrielle", "047D4B6A2F6480"),
    Aluno("Lyncoln", "Jurich", "lyncoln", "0485EB622F6480"),
    Aluno("Eduarda", "Schossler", "eduarda", "04C6676A2F6480", 10),
    Aluno("Amanda", "Belitz", "amanda", "0472EA622F6480"),
    Aluno("Fabiana", "Pimentel", "fabiana", "97F3965F"),
    Aluno("Agatha", "Duarte", "agatha", "E7CB925F", 16),
]


def ensure_user(aluno: Aluno, dry_run: bool = False) -> User:
    user = User.objects.filter(username=aluno.username).first()
    if user:
        changed = False
        if user.first_name != aluno.first_name:
            user.first_name = aluno.first_name
            changed = True
        if user.last_name != aluno.last_name:
            user.last_name = aluno.last_name
            changed = True
        if not user.is_active:
            user.is_active = True
            changed = True
        if changed and not dry_run:
            user.save()
    else:
        user = User(
            username=aluno.username,
            first_name=aluno.first_name,
            last_name=aluno.last_name,
            is_active=True,
        )
        user.set_unusable_password()
        if not dry_run:
            user.save()

    return user


def ensure_role(user: User, meta_semanal_segundos: int, dry_run: bool = False) -> None:
    if dry_run:
        return
    perfil, _ = PerfilUsuario.objects.get_or_create(user=user, defaults={"role": PerfilUsuario.ROLE_IC})
    meta = meta_semanal_segundos
    if perfil.meta_semanal_segundos != meta:
        perfil.meta_semanal_segundos = meta
        perfil.save(update_fields=["meta_semanal_segundos", "atualizado_em"])


def ensure_card(user: User, uid: str, dry_run: bool = False) -> CartaoRFID:
    cartao = CartaoRFID.objects.filter(uid=uid).first()
    if cartao:
        if cartao.usuario_id and cartao.usuario_id != user.pk:
            raise ValueError(
                f"UID {uid} já está associado a outro usuário "
                f"({cartao.usuario.username}); revise o cadastro antes de reassociar."
            )
        if cartao.usuario_id != user.id and not dry_run:
            cartao.usuario = user
            cartao.save(update_fields=["usuario"])
    else:
        if dry_run:
            return CartaoRFID(uid=uid, usuario=user)
        cartao = CartaoRFID.objects.create(uid=uid, usuario=user)
    return cartao


def main() -> int:
    parser = argparse.ArgumentParser(description="Cadastra alunos IC e associa UID RFID ao usuário.")
    parser.add_argument("--dry-run", action="store_true", help="Mostra o que seria criado sem salvar no banco")
    args = parser.parse_args()

    grupo_ic = Group.objects.filter(name="ic").first()
    if not grupo_ic and not args.dry_run:
        grupo_ic, _ = Group.objects.get_or_create(name="ic")

    print("== Cadastro de alunos/UID ==")
    for aluno in ALUNOS:
        user_existed = User.objects.filter(username=aluno.username).exists()
        user = ensure_user(aluno, dry_run=args.dry_run)
        if not args.dry_run and grupo_ic:
            user.groups.add(grupo_ic)
        ensure_role(user, aluno.meta_semanal_horas * 3600, dry_run=args.dry_run)
        ensure_card(user, aluno.uid, dry_run=args.dry_run)
        status = "existente" if user_existed else "novo, senha ainda não definida"
        print(f"- {aluno.first_name} {aluno.last_name} -> {aluno.uid} ({aluno.username}; {status})")

    if args.dry_run:
        print("\nDry-run concluído: nada foi salvo.")
    else:
        print("\nCadastro concluído com sucesso.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
