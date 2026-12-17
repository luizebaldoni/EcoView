def conta_principal(usuario):
    perfil = getattr(usuario, 'perfil', None)
    if perfil and perfil.conta_principal_id:
        return perfil.conta_principal
    return usuario
