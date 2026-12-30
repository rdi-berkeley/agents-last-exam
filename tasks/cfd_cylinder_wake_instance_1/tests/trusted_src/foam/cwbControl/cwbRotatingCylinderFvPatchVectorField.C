/*---------------------------------------------------------------------------*\
    Cylinder Wake benchmark - rotating cylinder wall for closed-loop control
\*---------------------------------------------------------------------------*/

#include "cwbRotatingCylinderFvPatchVectorField.H"
#include "addToRunTimeSelectionTable.H"
#include "uniformDimensionedFields.H"
#include "volFields.H"

Foam::cwbRotatingCylinderFvPatchVectorField::
cwbRotatingCylinderFvPatchVectorField
(
    const fvPatch& p,
    const DimensionedField<vector, volMesh>& iF,
    const dictionary& dict
)
:
    fixedValueFvPatchVectorField(p, iF, dict, false),
    origin_(dict.lookup<vector>("origin")),
    axis_(dict.lookup<vector>("axis")),
    omega_()
{
    if (dict.found("omega"))
    {
        omega_ = Function1<scalar>::New("omega", dimTime, unitRadians/dimTime, dict);
    }

    if (dict.found("value"))
    {
        fvPatchField<vector>::operator=
        (
            vectorField("value", iF.dimensions(), dict, p.size())
        );
    }
    else
    {
        updateCoeffs();
    }
}


Foam::cwbRotatingCylinderFvPatchVectorField::
cwbRotatingCylinderFvPatchVectorField
(
    const cwbRotatingCylinderFvPatchVectorField& pvf,
    const fvPatch& p,
    const DimensionedField<vector, volMesh>& iF,
    const fieldMapper& mapper
)
:
    fixedValueFvPatchVectorField(pvf, p, iF, mapper),
    origin_(pvf.origin_),
    axis_(pvf.axis_),
    omega_(pvf.omega_, false)
{}


Foam::cwbRotatingCylinderFvPatchVectorField::
cwbRotatingCylinderFvPatchVectorField
(
    const cwbRotatingCylinderFvPatchVectorField& pvf,
    const DimensionedField<vector, volMesh>& iF
)
:
    fixedValueFvPatchVectorField(pvf, iF),
    origin_(pvf.origin_),
    axis_(pvf.axis_),
    omega_(pvf.omega_, false)
{}


Foam::scalar Foam::cwbRotatingCylinderFvPatchVectorField::omega() const
{
    const objectRegistry& obr = db();

    if (obr.foundObject<uniformDimensionedScalarField>("cwbOmega"))
    {
        return
            obr.lookupObject<uniformDimensionedScalarField>("cwbOmega").value();
    }
    else if (omega_.valid())
    {
        return omega_->value(db().time().value());
    }

    return 0;
}


void Foam::cwbRotatingCylinderFvPatchVectorField::updateCoeffs()
{
    if (updated())
    {
        return;
    }

    const scalar w = omega();

    const vectorField Up
    (
        (-w)*((patch().Cf() - origin_) ^ (axis_/mag(axis_)))
    );

    // Remove the component normal to the polygonal wall faces
    const vectorField n(patch().nf());
    vectorField::operator=(Up - n*(n & Up));

    fixedValueFvPatchVectorField::updateCoeffs();
}


void Foam::cwbRotatingCylinderFvPatchVectorField::write(Ostream& os) const
{
    fvPatchVectorField::write(os);
    writeEntry(os, "origin", origin_);
    writeEntry(os, "axis", axis_);
    if (omega_.valid())
    {
        writeEntry(os, omega_());
    }
    writeEntry(os, "value", *this);
}


namespace Foam
{
    makePatchTypeField
    (
        fvPatchVectorField,
        cwbRotatingCylinderFvPatchVectorField
    );
}
