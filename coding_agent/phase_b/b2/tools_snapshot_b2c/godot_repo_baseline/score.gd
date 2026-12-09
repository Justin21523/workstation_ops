extends Node
class_name Score

signal changed(value: int)

var value: int = 0

func add(n: int) -> void:
	value += n
	changed.emit(value)

func reset() -> void:
	value = 0
	changed.emit(value)
