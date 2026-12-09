namespace Lemmastep.ListStep

/-- 自制列表，避开一行 exact List.* -/
inductive L (α : Type) where
  | nil : L α
  | cons : α → L α → L α

open L

def length {α : Type} : L α → Nat
  | nil => 0
  | cons _ xs => length xs + 1

def append {α : Type} : L α → L α → L α
  | nil, ys => ys
  | cons x xs, ys => cons x (append xs ys)

def reverse {α : Type} : L α → L α
  | nil => nil
  | cons x xs => append (reverse xs) (cons x nil)

def map {α β : Type} (f : α → β) : L α → L β
  | nil => nil
  | cons x xs => cons (f x) (map f xs)

theorem length_nil {α : Type} : length (nil : L α) = 0 := rfl

theorem length_append {α : Type} (xs ys : L α) :
    length (append xs ys) = length xs + length ys := by
  induction xs with
  | nil => simp [append, length]
  | cons x xs ih =>
      simp [append, length, ih]
      ac_rfl

/-- 辅助：右单位 -/
theorem append_nil {α : Type} (xs : L α) : append xs nil = xs := by
  induction xs with
  | nil => rfl
  | cons x xs ih => simp [append, ih]

/-- 辅助：拼接结合 -/
theorem append_assoc {α : Type} (xs ys zs : L α) :
    append (append xs ys) zs = append xs (append ys zs) := by
  induction xs with
  | nil => rfl
  | cons x xs ih => simp [append, ih]

/-- 辅助：反转与拼接（反转对合依赖） -/
theorem reverse_append {α : Type} (xs ys : L α) :
    reverse (append xs ys) = append (reverse ys) (reverse xs) := by
  induction xs with
  | nil => simp [append, reverse, append_nil]
  | cons x xs ih =>
      simp [append, reverse, ih, append_assoc]

theorem length_reverse {α : Type} (xs : L α) :
    length (reverse xs) = length xs := by
  induction xs with
  | nil => rfl
  | cons x xs ih =>
      simp [reverse, length_append, length, ih, Nat.add_comm]

/-- 反转对合：两次反转还原原表 -/
theorem reverse_reverse {α : Type} (xs : L α) :
    reverse (reverse xs) = xs := by
  induction xs with
  | nil => rfl
  | cons x xs ih =>
      simp [reverse, append, reverse_append, append_nil, ih]

/-- 卡点：map 保长 -/
theorem length_map_gap {α β : Type} (f : α → β) (xs : L α) :
    length (map f xs) = length xs := by
  sorry

end Lemmastep.ListStep
