import Release

/-! Worker launch decisions over a complete project inventory. -/
namespace Worker

/-- VM name and Compute Engine instance ID for the selected secret. -/
abbrev Holder := String × Option String

def accepts (lease : Option Holder) (seen : List Holder) : Bool :=
  match lease with
  | none => seen.isEmpty
  | some vm => !seen.isEmpty && seen.all fun h =>
      h.1 == vm.1 && decide (Release.SameId vm.2 h.2)

theorem admission (seen : List Holder) : accepts none seen = true ↔ seen = [] := by
  simp [accepts]

theorem activation (vm : Holder) (seen : List Holder) :
    accepts (some vm) seen = true ↔
      seen ≠ [] ∧ ∀ h ∈ seen, h.1 = vm.1 ∧ Release.SameId vm.2 h.2 := by
  simp [accepts, List.all_eq_true]

/-- A competing instance blocks activation anywhere in the paginated inventory. -/
theorem conflict (vm h : Holder) (before after : List Holder) (other : h.2 ≠ vm.2) :
    accepts (some vm) (before ++ h :: after) = false := by
  apply Bool.eq_false_iff.mpr
  intro ok
  exact other ((activation vm _ |>.mp ok).2 h (by simp)).2.1.symm

/-- Images arrive newest first. The flags record eligibility and cached tunnel tools. -/
abbrev Image := Bool × Bool

def pick (requested : Bool) (images : List Image) : Option Image :=
  images.find? fun i => i.1 && (requested || !i.2)

theorem plain (images : List Image) :
    pick false images = if (true, false) ∈ images then some (true, false) else none := by
  induction images with
  | nil => rfl
  | cons i tail ih =>
    obtain ⟨eligible, tools⟩ := i
    cases eligible <;> cases tools <;> simp [pick, List.find?] at ih ⊢ <;> exact ih

end Worker
