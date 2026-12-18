{ lib, python3 }:

python3.pkgs.buildPythonPackage {
  pname = "repo-connect";
  version = "0.1.0";
  pyproject = true;

  src = lib.cleanSourceWith {
    filter = path: type:
      let
        base = builtins.baseNameOf path;
      in
      !(builtins.elem base [
        ".direnv"
        ".git"
        ".mypy_cache"
        ".pytest_cache"
        ".ruff_cache"
        ".venv"
        "__pycache__"
        "build"
        "dist"
        "result"
      ]);
    src = ./..;
  };

  build-system = with python3.pkgs; [
    setuptools
  ];

  nativeCheckInputs = with python3.pkgs; [
    pytestCheckHook
  ];

  pythonImportsCheck = [ "repo_connect" ];

  meta = with lib; {
    description = "Declarative pub/sub connections between GitHub repositories via repository_dispatch";
    homepage = "https://github.com/Cairnstew-Projects/repo-connect";
    license = licenses.mit;
    maintainers = [ ];
    mainProgram = "repo-connect";
  };
}
